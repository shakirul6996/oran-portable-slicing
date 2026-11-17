#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/.." && pwd)
args=(--project-directory "$ROOT" -p oran-portable -f "$ROOT/compose.yaml")
if [[ -f "$ROOT/release/images.published.env" ]]; then
  args+=(--env-file "$ROOT/release/images.published.env")
fi
exec env -u NS3_RELEASE_IMAGE -u OPEN5GS_RELEASE_IMAGE -u FLEXRIC_RELEASE_IMAGE \
  -u GUI_RELEASE_IMAGE -u BRIDGE_RELEASE_IMAGE docker compose "${args[@]}" "$@"
