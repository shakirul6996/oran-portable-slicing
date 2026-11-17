#!/usr/bin/env bash
# Colleague's NEW Linux test PC only. Never run alongside the existing PC2 stack.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT"
existing=$(docker ps -aq --filter label=com.docker.compose.project=oran-portable)
if [[ -n "$existing" ]]; then
  echo 'Existing oran-portable containers found. Refusing to change them. Use the existing GUI or inspect the existing deployment.' >&2
  exit 1
fi
for name in oran-portable-open5gs oran-portable-flexric oran-portable-ns3 oran-portable-influxdb oran-portable-gui oran-portable-gui-bridge oran-portable-gui-pusher; do
  if docker container inspect "$name" >/dev/null 2>&1; then echo "Container collision: $name" >&2; exit 1; fi
done
mkdir -p logs telemetry runtime-lifecycle runtime-config
# Dedicated local lab directories, shared by image root and simulator UID 1000.
chmod 0777 logs telemetry runtime-lifecycle runtime-config
if [[ ! -f runtime-config/simulation.env ]]; then cp runtime-config/simulation.env.example runtime-config/simulation.env; fi
./scripts/compose.sh config --quiet
./scripts/compose.sh --profile simulation --profile demo-traffic pull
./scripts/compose.sh --profile simulation --profile demo-traffic create --no-build ns3-ran demo-traffic
./scripts/compose.sh up -d --no-build open5gs flexric influxdb gui gui-bridge gui-pusher
for container in oran-portable-ns3; do
  [[ $(docker inspect -f '{{.State.Status}}' "$container") == created ]] || { echo 'ns3 unexpectedly active; stop acceptance and inspect logs' >&2; exit 1; }
done
for attempt in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8000/ >/dev/null; then
    echo 'TESTING RELEASE ready: http://127.0.0.1:8000 — Simulation inactive; click Start new.'
    exit 0
  fi
  sleep 1
done
echo 'GUI readiness timed out. Inspect ./scripts/compose.sh logs gui' >&2
exit 1
