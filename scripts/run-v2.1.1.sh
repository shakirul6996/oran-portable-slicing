#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[[ -f .env.v2.1.1 && -f runtime-secrets/subscriber_db.csv ]] || { echo 'Run setup-v2.1.1.sh first.' >&2; exit 2; }
grep -qx 'REGISTRY_IMAGES_VERIFIED=1' .env.v2.1.1 || { echo 'Registry tags/digests have not been verified; refusing startup.' >&2; exit 3; }
compose=(docker compose --env-file .env.v2.1.1 -f compose.portable-v2.1.1.yaml)
"${compose[@]}" pull open5gs flexric influxdb gui gui-bridge gui-pusher udp-receiver
"${compose[@]}" --profile simulation pull ns3-ran
if grep -qx 'PC2_ENABLE_TRAFFIC=1' .env.v2.1.1; then "${compose[@]}" --profile demo-traffic pull demo-traffic; fi
python3 scripts/verify-image-ids.py
"${compose[@]}" up -d --no-build open5gs flexric influxdb gui gui-bridge gui-pusher udp-receiver
"${compose[@]}" --profile simulation create --no-build --no-recreate ns3-ran
if grep -qx 'PC2_ENABLE_TRAFFIC=1' .env.v2.1.1; then "${compose[@]}" --profile demo-traffic create --no-build --no-recreate demo-traffic; fi
"${compose[@]}" exec -T flexric cmake --build /opt/flexric/build --target xapp_kpm_moni --parallel 2
if [[ -f runtime-lifecycle/kpm-monitor.pid ]]; then
  old_pid=$(cat runtime-lifecycle/kpm-monitor.pid)
  if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
    cmd=$(tr '\0' ' ' <"/proc/$old_pid/cmdline" 2>/dev/null || true)
    [[ "$cmd" == *"scripts/kpm_monitor.py"* ]] || { echo 'KPM monitor PID file belongs to another process; refusing duplicate.' >&2; exit 4; }
  else rm -f runtime-lifecycle/kpm-monitor.pid; fi
fi
if [[ ! -f runtime-lifecycle/kpm-monitor.pid ]]; then
  nohup python3 -I scripts/kpm_monitor.py --root "$PWD" >>logs/kpm-monitor-supervisor.log 2>&1 </dev/null &
  echo $! > runtime-lifecycle/kpm-monitor.pid
fi
echo 'Infrastructure is ready; ns3-ran and demo-traffic are created but not running.'
echo 'Open http://127.0.0.1:8000; use GUI Start New to launch ns-3.'
