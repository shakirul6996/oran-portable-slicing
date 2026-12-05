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

"${compose[@]}" pull open5gs flexric influxdb gui gui-bridge gui-pusher
"${compose[@]}" up -d --no-build open5gs flexric influxdb gui gui-bridge gui-pusher
# Create the one-use-gated RAN container without starting it. GUI Start New
# remains the only normal path that starts this container.
"${compose[@]}" --profile simulation create --no-build --no-recreate ns3-ran
if grep -qx 'PC2_ENABLE_TRAFFIC=1' .env.v2.1; then
  "${compose[@]}" --profile demo-traffic create --no-build --no-recreate demo-traffic
fi

echo "Infrastructure is up; ns3-ran and optional demo-traffic are created but not running."
echo "Open http://127.0.0.1:8000 and use Start New to launch a simulation."
