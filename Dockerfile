FROM node:22-bookworm AS build

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv python3-pip nginx ca-certificates curl gnupg && mkdir -p --mode=0755 /usr/share/keyrings && curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg && printf '%s\n' 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' > /etc/apt/sources.list.d/cloudflared.list && apt-get update && apt-get install -y --no-install-recommends cloudflared && rm -rf /var/lib/apt/lists/* && setpriv --version

# Reproducible installs: npm cannot consume pnpm-lock.yaml, so use pnpm with
# the committed lockfile (the build fails if package.json and lock drift).
# pnpm-workspace.yaml carries allowBuilds (pnpm 11 strictDepBuilds).
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml frontend/
RUN cd frontend && npm install -g pnpm@11.24.0 --no-audit --no-fund && pnpm install --frozen-lockfile
COPY frontend/ frontend/
ARG NEXT_PUBLIC_API_URL=/api
ARG NEXT_PUBLIC_APP_NAME=CRM Sofia
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_APP_NAME=$NEXT_PUBLIC_APP_NAME
RUN cd frontend && pnpm run typecheck && pnpm run build

COPY backend/ backend/
RUN python3 -m pip install --break-system-packages ./backend

COPY deploy/sofia/nginx.conf /etc/nginx/nginx.conf
COPY deploy/sofia/start.sh /usr/local/bin/sofia-start
# nginx -t fails the build on a broken config instead of taking the site down;
# setpriv gates the non-root runtime (missing binary = build stops here).
RUN chmod +x /usr/local/bin/sofia-start && mkdir -p /app/data /run/nginx \
 && nginx -t \
 && useradd --system --uid 10001 --create-home appuser \
 && mkdir -p /var/cache/nginx /var/lib/nginx \
 && chown -R appuser:appuser /var/cache/nginx /var/lib/nginx \
 && setpriv --reuid=appuser --regid=appuser --init-groups true

EXPOSE 8080
CMD ["/usr/local/bin/sofia-start"]
