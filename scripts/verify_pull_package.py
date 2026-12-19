#!/usr/bin/env python3
"""Verify fresh-PC pull-only runtime package."""
from pathlib import Path
import json
import subprocess

root = Path(__file__).resolve().parents[1]
required = [
    "compose.portable-v2.1.1.yaml",
    ".env.v2.1.1.example",
    "scripts/run-v2.1.1.sh",
    "scripts/verify-image-ids.py",
    "scripts/kpm_monitor.py",
    "scripts/core.sh",
    "scripts/pc2_launch.py",
    "scripts/pc2_run_scenario.sh",
    "open5gs/add_users.py",
    "open5gs/open5gs-5gc.yml.in",
    "config/flexric.conf",
    "xapp/kpm.c",
]
missing = [x for x in required if not (root / x).is_file()]
if missing:
    raise SystemExit("FAIL: missing runtime files: " + ", ".join(missing))

env = root / ".env.v2.1.1"
if not env.is_file():
    raise SystemExit("FAIL: run setup first")

cmd = [
    "docker", "compose", "--profile", "simulation",
    "--env-file", str(env),
    "-f", str(root / "compose.portable-v2.1.1.yaml"),
    "config", "--format", "json",
]
result = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
if result.returncode:
    raise SystemExit("FAIL: Docker Compose configuration: " + result.stderr)

services = json.loads(result.stdout)["services"]
if any("build" in service for service in services.values()):
    raise SystemExit("FAIL: source builds are not allowed")

ns3 = services["ns3-ran"]
if ns3.get("restart") != "no" or "simulation" not in ns3.get("profiles", []):
    raise SystemExit("FAIL: ns-3 lifecycle gate missing")

secrets_mount = [
    v for v in ns3.get("volumes", [])
    if v.get("target") == "/run/secrets/subscriber_db.csv"
]
if len(secrets_mount) != 1 or not secrets_mount[0].get("read_only"):
    raise SystemExit("FAIL: subscriber secret must be read-only")

missing_mounts = [
    v["source"]
    for service in services.values()
    for v in service.get("volumes", [])
    if v.get("type") == "bind" and not Path(v["source"]).exists()
]
if missing_mounts:
    raise SystemExit("FAIL: missing bind mounts: " + ", ".join(missing_mounts))

print("PASS: pull-only package, Compose, ns-3 gate and bind mounts")
