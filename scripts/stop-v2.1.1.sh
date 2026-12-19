#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ -f runtime-lifecycle/kpm-monitor.pid ]]; then
  pid=$(cat runtime-lifecycle/kpm-monitor.pid)
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    cmd=$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null || true)
    [[ "$cmd" == *"scripts/kpm_monitor.py"* ]] || { echo 'KPM monitor PID mismatch; refusing to signal process.' >&2; exit 3; }
    kill -TERM "$pid"
    for _ in {1..30}; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
  fi
  rm -f runtime-lifecycle/kpm-monitor.pid
fi
exec docker compose --env-file .env.v2.1.1 -f compose.portable-v2.1.1.yaml \
  --profile simulation --profile demo-traffic stop gui-pusher gui-bridge gui ns3-ran demo-traffic udp-receiver flexric open5gs influxdb
