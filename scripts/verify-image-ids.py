#!/usr/bin/env python3
"""Fail-closed verification against published Docker registry manifest digests."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
image_map = json.loads((ROOT / "release/image-config-ids.json").read_text())

for role in ("open5gs", "flexric", "influxdb", "gui", "ns3"):
    entry = image_map["images"][role]
    reference = entry["reference"]
    if role == "influxdb":
        expected_repo_digest = entry.get("expected_repo_digest")
    else:
        digest = entry.get("registry_manifest_digest")
        if not isinstance(digest, str) or not digest.startswith("sha256:"):
            raise SystemExit(f"FAIL: {role} published registry digest is missing")
        repository = reference.rsplit(":", 1)[0]
        expected_repo_digest = f"{repository}@{digest}"

    if not expected_repo_digest or "@sha256:" not in expected_repo_digest:
        raise SystemExit(f"FAIL: {role} has no pinned registry digest")

    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise SystemExit(f"FAIL: cannot inspect pulled image: {role}")
    try:
        repo_digests = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise SystemExit(f"FAIL: malformed Docker RepoDigests for {role}")
    if expected_repo_digest not in (repo_digests or []):
        raise SystemExit(f"FAIL: {role} registry manifest digest mismatch")

    print(f"PASS: {role} published digest matches")

print("PASS: all five release image registry digests verified.")
