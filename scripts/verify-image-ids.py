#!/usr/bin/env python3
"""Fail-closed verification of the release's local image identities."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP = json.loads((ROOT / "release/image-config-ids.json").read_text())
ENV = {}
for line in (ROOT / ".env.v2.1.1").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        key, value = line.split("=", 1)
        ENV[key] = value

if ENV.get("REGISTRY_IMAGES_VERIFIED") != "1":
    raise SystemExit("FAIL: registry image identity gate is not enabled")

for role in ("open5gs", "flexric", "influxdb", "gui", "ns3"):
    entry = MAP["images"][role]
    reference = entry["reference"]
    if role == "influxdb":
        expected = entry.get("expected_repo_digest")
        if not expected or "@sha256:" not in expected:
            raise SystemExit("FAIL: InfluxDB RepoDigest is not pinned in the release map")
        result = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference],
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise SystemExit("FAIL: cannot inspect image for influxdb")
        try:
            repo_digests = json.loads(result.stdout)
        except json.JSONDecodeError:
            raise SystemExit("FAIL: Docker returned an unreadable InfluxDB RepoDigest list")
        if expected not in (repo_digests or []):
            raise SystemExit("FAIL: InfluxDB RepoDigest mismatch")
        continue

    expected = entry.get("expected_config_id")
    if not expected or not expected.startswith("sha256:"):
        raise SystemExit(f"FAIL: {role} expected image config ID is pending")
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", reference],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise SystemExit(f"FAIL: cannot inspect image for {role}")
    if result.stdout.strip() != expected:
        raise SystemExit(f"FAIL: {role} image config ID mismatch")

print("PASS: all release image identities match the reviewed map.")
