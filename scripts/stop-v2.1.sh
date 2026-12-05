#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec docker compose --env-file .env.v2.1 -f compose.portable-v2.1.yaml \
  --profile simulation --profile demo-traffic \
  stop gui-pusher gui-bridge gui ns3-ran demo-traffic flexric open5gs influxdb
