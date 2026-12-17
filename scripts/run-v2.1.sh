#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

[[ -f .env.v2.1 && -f config/open5gs.env && -f runtime-secrets/subscriber_db.csv ]] || {
  echo "Run ./scripts/setup-v2.1.sh first." >&2; exit 2;
}
grep -qx 'PORTABLE_REGISTRY_TAGS_VERIFIED=1' .env.v2.1 || {
  echo "Registry tags have not been verified; refusing to pull proposed references." >&2; exit 3;
}
compose=(docker compose --env-file .env.v2.1 -f compose.portable-v2.1.yaml)

# Refuse to alter an active RAN experiment.
if [[ "$(docker inspect -f '{{.State.Running}}' oran-portable-ns3 2>/dev/null || true)" == "true" ]]; then
  echo "ERROR: ns3-ran is running; stop it through GUI before upgrading." >&2
  exit 4
fi
# Pull gated ns3 as well as infrastructure before replacing any containers.
"${compose[@]}" --profile simulation pull open5gs flexric influxdb gui gui-bridge gui-pusher ns3-ran
if grep -qx 'PC2_ENABLE_TRAFFIC=1' .env.v2.1; then
  "${compose[@]}" --profile demo-traffic pull demo-traffic
fi
"${compose[@]}" up -d --no-build open5gs flexric influxdb gui gui-bridge gui-pusher
# Create the one-use-gated RAN container without starting it. GUI Start New
# remains the only normal path that starts this container.
"${compose[@]}" --profile simulation up --no-start --no-build --no-deps --force-recreate --pull never ns3-ran
if grep -qx 'PC2_ENABLE_TRAFFIC=1' .env.v2.1; then
  if [[ "$(docker inspect -f '{{.State.Running}}' oran-portable-demo-traffic 2>/dev/null || true)" == "true" ]]; then
    echo "ERROR: demo traffic is running; stop it through GUI before upgrading." >&2
    exit 5
  fi
  "${compose[@]}" --profile demo-traffic up --no-start --no-build --no-deps --force-recreate --pull never demo-traffic
fi

echo "Infrastructure is up; ns3-ran and optional demo-traffic are created but not running."
echo "Open http://127.0.0.1:8000 and use Start New to launch a simulation."
