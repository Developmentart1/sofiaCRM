#!/bin/sh
# Loki + Promtail + Grafana for cherryserver (rootless podman, no sudo).
# Grafana/Loki bind 127.0.0.1 only: view with
#   ssh -N -L 3300:127.0.0.1:3300 miguelic@100.111.170.59
set -e
cd /home/miguelic/monitoring

podman rm -f loki promtail grafana 2>/dev/null || true
podman network rm -f monitoring 2>/dev/null || true
podman network create monitoring

mkdir -p data/loki data/grafana
# grafana/loki images run as non-root uids without entries on this host;
# the dirs are private to this user and the ports are localhost-only.
chmod 777 data/loki data/grafana

set -a
. ./grafana.env
set +a

podman run -d --name loki --network monitoring --restart unless-stopped \
  -v /home/miguelic/monitoring/data/loki:/loki \
  -v /home/miguelic/monitoring/loki.yaml:/etc/loki/local-config.yaml:ro \
  -p 127.0.0.1:3100:3100 \
  docker.io/grafana/loki:2.9.4

podman run -d --name promtail --network monitoring --restart unless-stopped --user 0 --group-add keep-groups \
  -v /var/log:/var/log:ro \
  -v /home/miguelic/monitoring/promtail.yaml:/etc/promtail/config.yaml:ro \
  docker.io/grafana/promtail:2.9.4

podman run -d --name grafana --network monitoring --restart unless-stopped \
  -v /home/miguelic/monitoring/data/grafana:/var/lib/grafana \
  -v /home/miguelic/monitoring/grafana-datasources.yaml:/etc/grafana/provisioning/datasources/loki.yaml:ro \
  -e GF_SECURITY_ADMIN_PASSWORD \
  -p 127.0.0.1:3300:3000 \
  docker.io/grafana/grafana:10.4.1

sleep 8
echo "loki:   $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3100/ready)"
echo "grafana: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3300/api/health)"
