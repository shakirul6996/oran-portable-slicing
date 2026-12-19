#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
umask 077
mkdir -p runtime-lifecycle runtime-config logs telemetry
install -d -m 2750 runtime-secrets
chmod 2750 runtime-secrets
if [[ ! -e .env.v2.1.1 ]]; then
  python3 - <<'PYENV'
from pathlib import Path
import os, secrets
p=Path('.env.v2.1.1.example').read_text()
p=p.replace('INFLUXDB_PASSWORD=GENERATED_BY_SETUP','INFLUXDB_PASSWORD='+secrets.token_urlsafe(32))
p=p.replace('HOST_GID=GENERATED_BY_SETUP','HOST_GID='+str(os.getgid()))
Path('.env.v2.1.1').write_text(p)
PYENV
fi
chmod 600 .env.v2.1.1
if grep -qx 'INFLUXDB_PASSWORD=GENERATED_BY_SETUP' .env.v2.1.1 || grep -qx 'HOST_GID=GENERATED_BY_SETUP' .env.v2.1.1; then
  echo 'Local environment template is not initialized; refusing startup.' >&2; exit 2
fi
if [[ ! -e config/open5gs.env ]]; then install -m 600 config/open5gs.env.example config/open5gs.env; else chmod 600 config/open5gs.env; fi
if [[ ! -e runtime-config/simulation.env ]]; then install -m 600 runtime-config/simulation.env.example runtime-config/simulation.env; else chmod 600 runtime-config/simulation.env; fi
if [[ ! -e runtime-secrets/subscriber_db.csv ]]; then
  python3 -I scripts/generate_demo_subscribers.py --ues 10 --output runtime-secrets/subscriber_db.csv
fi
chmod 640 runtime-secrets/subscriber_db.csv
python3 -I scripts/verify_pull_package.py
echo 'v2.1.1 local configuration and fresh subscriber records prepared; no credential values were displayed.'
