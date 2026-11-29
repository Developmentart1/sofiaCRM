#!/bin/sh
set -eu
mkdir -p /app/data /run/nginx /var/cache/nginx /var/lib/nginx

# The mounted data volume can be root-owned: fix it, then drop privileges for
# every long-running process (uvicorn, next, cloudflared, nginx).
chown -R appuser:appuser /app/data /run/nginx /var/cache/nginx /var/lib/nginx

if [ ! -f /app/data/.migrated ]; then
  cd /app/backend
  alembic upgrade head
  touch /app/data/.migrated
  chown appuser:appuser /app/data/.migrated
fi

cd /app/backend
setpriv --reuid=appuser --regid=appuser --init-groups \
  uvicorn src.main:app --host 127.0.0.1 --port 8000 --workers 2 &
backend_pid=$!

cd /app/frontend
setpriv --reuid=appuser --regid=appuser --init-groups \
  npm start -- -p 3000 &
frontend_pid=$!

# tunnel: token lives in /app/data/.tunnel-token (mounted volume); no file, no
# tunnel. Never pass the token via argv (visible in `ps`): prefer --token-file,
# fall back to the TUNNEL_TOKEN env var on older cloudflared builds.
tunnel_pid=""
if [ -f /app/data/.tunnel-token ]; then
  chown appuser:appuser /app/data/.tunnel-token
  chmod 600 /app/data/.tunnel-token
  setpriv --reuid=appuser --regid=appuser --init-groups /bin/sh -c '
    while true; do
      if cloudflared tunnel run --help 2>&1 | grep -q -- "--token-file"; then
        cloudflared tunnel --no-autoupdate run --token-file /app/data/.tunnel-token
      else
        TUNNEL_TOKEN="$(cat /app/data/.tunnel-token)" cloudflared tunnel --no-autoupdate run
      fi
      sleep 5
    done' &
  tunnel_pid=$!
fi

cleanup() {
  kill "$backend_pid" "$frontend_pid" $tunnel_pid 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

setpriv --reuid=appuser --regid=appuser --init-groups nginx -g 'daemon off;'
