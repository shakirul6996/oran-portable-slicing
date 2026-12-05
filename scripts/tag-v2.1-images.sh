#!/usr/bin/env bash
# Adds local candidate tags only. Never pushes to Docker Hub.
set -euo pipefail
if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <verified-clean-local-open5gs-image-tag>" >&2
  exit 2
fi
OPEN5GS_SOURCE="$1"
NS3_SOURCE="oran-portable-ns3:pc2-scheduler-opt-20261204T115811Z"
FLEXRIC_SOURCE="oran-portable-flexric:pc2-phase1-v1"
GUI_SOURCE="oran-portable-gui:pc2-cell-kpis-20261126T080002Z"

if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon unavailable; no tags were created." >&2; exit 3
fi
sources=("$OPEN5GS_SOURCE" "$NS3_SOURCE" "$FLEXRIC_SOURCE" "$GUI_SOURCE")
targets=(
  "shakirulewu/oran-portable:open5gs-v2.1"
  "shakirulewu/oran-portable:ns3-v2.1"
  "shakirulewu/oran-portable:flexric-v2.1"
  "shakirulewu/oran-portable:gui-v2.1"
)
for source in "${sources[@]}"; do
  docker image inspect "$source" >/dev/null 2>&1 || {
    echo "Required verified local source image is unavailable; no tags were created." >&2; exit 4;
  }
done
for target in "${targets[@]}"; do
  if docker image inspect "$target" >/dev/null 2>&1; then
    echo "Refusing to overwrite an existing local release tag; no tags were created." >&2; exit 5
  fi
done
for i in "${!targets[@]}"; do
  docker image tag "${sources[$i]}" "${targets[$i]}"
done
for i in "${!targets[@]}"; do
  source_id="$(docker image inspect --format '{{.Id}}' "${sources[$i]}")"
  target_id="$(docker image inspect --format '{{.Id}}' "${targets[$i]}")"
  [[ "$source_id" == "$target_id" ]] || {
    echo "Local image identity mismatch after tagging; stop before any push." >&2; exit 6;
  }
done
echo "Local v2.1 tags created and image IDs matched. Nothing was pushed."
