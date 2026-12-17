#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

mkdir -p runtime-lifecycle runtime-config logs telemetry runtime-secrets
chmod 700 runtime-secrets

if [[ ! -e .env.v2.1 ]]; then
  python3 - <<'PY'
from pathlib import Path
import secrets
src = Path('.env.v2.1.example').read_text()
src = src.replace('INFLUXDB_PASSWORD=GENERATED_BY_SETUP',
                  'INFLUXDB_PASSWORD=' + secrets.token_urlsafe(32))
Path('.env.v2.1').write_text(src)
PY
  chmod 600 .env.v2.1
else
  chmod 600 .env.v2.1
fi
# Migrate only the superseded default GUI tag. Do not override custom image pins.
if grep -qx 'GUI_IMAGE=shakirulewu/oran-portable:gui-v2.1' .env.v2.1; then
  sed -i 's|^GUI_IMAGE=shakirulewu/oran-portable:gui-v2.1$|GUI_IMAGE=shakirulewu/oran-portable:gui-v2.1.1|' .env.v2.1
  echo "Migrated legacy GUI tag to gui-v2.1.1."
fi
if grep -qx 'INFLUXDB_PASSWORD=GENERATED_BY_SETUP' .env.v2.1; then
  python3 - <<'PY'
from pathlib import Path
import secrets
p = Path('.env.v2.1')
data = p.read_text().replace('INFLUXDB_PASSWORD=GENERATED_BY_SETUP',
                             'INFLUXDB_PASSWORD=' + secrets.token_urlsafe(32))
p.write_text(data)
PY
  chmod 600 .env.v2.1
fi

if [[ ! -e config/open5gs.env ]]; then
  install -m 600 config/open5gs.env.example config/open5gs.env
else
  chmod 600 config/open5gs.env
fi
if [[ ! -e runtime-config/simulation.env ]]; then
  install -m 600 runtime-config/simulation.env.example runtime-config/simulation.env
else
  chmod 600 runtime-config/simulation.env
fi
if [[ ! -e runtime-secrets/subscriber_db.csv ]]; then
  python3 scripts/generate_demo_subscribers.py --ues 10 \
    --output runtime-secrets/subscriber_db.csv
  chmod 600 runtime-secrets/subscriber_db.csv
fi
chmod 600 runtime-secrets/subscriber_db.csv

echo "v2.1 local configuration prepared. Subscriber credentials are installation-local and were not displayed."
echo "Review .env.v2.1 and config/open5gs.env before startup; release-candidate fresh-PC acceptance remains pending."
