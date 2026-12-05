#!/usr/bin/env bash
# Build only a sanitized local Open5GS image. This script never pushes or tags
# a public registry reference.
set -euo pipefail
PACKAGE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE_ROOT="${PORTABLE_BUILD_INPUTS_ROOT:-$(cd "$PACKAGE_DIR/../.." && pwd)}"
TAG="${1:-}"
if [[ -z "$TAG" || "$TAG" == *shakirulewu/oran-portable* ]]; then
  echo "Usage: $0 <unique-local-image-tag> (must not be a Docker Hub release reference)" >&2
  exit 2
fi

for path in build-support locks vendor; do
  [[ -d "$SOURCE_ROOT/$path" ]] || { echo "Missing locked build input directory: $path" >&2; exit 3; }
done
for path in build-support/bootstrap-ca.pem build-support/apt-snapshot.sh \
  locks/apt-core.txt locks/sources.json locks/vendor.json locks/npm.json \
  locks/wheels.json vendor/open5gs.tar.gz vendor/node-v20.19.5-linux-x64.tar.xz \
  vendor/mongodb-org-server_6.0.27_amd64.deb vendor/npm vendor/core-wheels; do
  [[ -e "$SOURCE_ROOT/$path" ]] || { echo "Missing locked Open5GS input: $path" >&2; exit 3; }
done

if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon is unavailable; no image was built." >&2
  exit 4
fi
if docker image inspect "$TAG" >/dev/null 2>&1; then
  echo "Refusing to overwrite an existing local tag." >&2
  exit 5
fi

CONTEXT="$(mktemp -d "$PACKAGE_DIR/.open5gs-build-context.XXXXXX")"
cleanup() { rm -rf "$CONTEXT"; }
trap cleanup EXIT
mkdir -p "$CONTEXT/open5gs" "$CONTEXT/build-support" "$CONTEXT/locks" \
  "$CONTEXT/vendor/npm" "$CONTEXT/vendor/core-wheels"
cp "$PACKAGE_DIR/.dockerignore" "$CONTEXT/.dockerignore"
cp "$PACKAGE_DIR/open5gs/Dockerfile" "$CONTEXT/open5gs/Dockerfile"
cp "$PACKAGE_DIR/open5gs/open5gs-5gc.yml.in" \
   "$PACKAGE_DIR/open5gs/open5gs_entrypoint.sh" \
   "$PACKAGE_DIR/open5gs/add_users.py" "$PACKAGE_DIR/open5gs/setup_tun.py" \
   "$CONTEXT/open5gs/"
cp -a "$SOURCE_ROOT/build-support/." "$CONTEXT/build-support/"
cp -a "$SOURCE_ROOT/locks/." "$CONTEXT/locks/"
# This development-only lock records a hash for the old subscriber CSV. It is
# not consumed by the image recipe and is deliberately omitted from context.
rm -f "$CONTEXT/locks/project.json" "$CONTEXT/locks/acquisition-probe.json"
cp "$SOURCE_ROOT"/vendor/*.tar.gz "$CONTEXT/vendor/"
cp "$SOURCE_ROOT/vendor/node-v20.19.5-linux-x64.tar.xz" \
   "$SOURCE_ROOT/vendor/mongodb-org-server_6.0.27_amd64.deb" "$CONTEXT/vendor/"
cp -a "$SOURCE_ROOT/vendor/npm/." "$CONTEXT/vendor/npm/"
cp -a "$SOURCE_ROOT/vendor/core-wheels/." "$CONTEXT/vendor/core-wheels/"

python3 "$PACKAGE_DIR/scripts/verify_open5gs_release.py" \
  --context-root "$CONTEXT" --scan-archives
python3 "$PACKAGE_DIR/scripts/verify_open5gs_release.py" --docker-context-probe

if ! docker build --pull=false --no-cache -f "$CONTEXT/open5gs/Dockerfile" \
  -t "$TAG" "$CONTEXT" >/dev/null 2>&1; then
  echo "Open5GS image build failed; no public tag was written." >&2
  exit 6
fi

IMAGE_ARCHIVE="$CONTEXT/open5gs-image.tar"
if ! docker image save -o "$IMAGE_ARCHIVE" "$TAG" >/dev/null 2>&1; then
  docker image rm "$TAG" >/dev/null 2>&1 || true
  echo "Could not save image for layer verification; removed the newly built local tag." >&2
  exit 7
fi
if ! python3 "$PACKAGE_DIR/scripts/verify_open5gs_release.py" \
  --image-archive "$IMAGE_ARCHIVE" >/dev/null 2>&1; then
  docker image rm "$TAG" >/dev/null 2>&1 || true
  echo "Image layer check failed; removed only the newly built local tag." >&2
  exit 8
fi
IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$TAG")"
printf 'Verified sanitized local Open5GS candidate: %s (%s)\n' "$TAG" "$IMAGE_ID"
printf 'No registry push or public tag operation was performed.\n'
