#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! docker info >/dev/null 2>&1; then
  echo "ERROR: Docker is not running or permission is denied."
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "ERROR: Docker Compose v2 is required."
  exit 1
fi

echo "Preparing Portable O-RAN Simulator v2.1..."
bash scripts/setup-v2.1.sh

# v2.1 images have been published to Docker Hub.
sed -i \
  's/^PORTABLE_REGISTRY_TAGS_VERIFIED=0$/PORTABLE_REGISTRY_TAGS_VERIFIED=1/' \
  .env.v2.1

echo "Pulling images and starting services..."
bash scripts/run-v2.1.sh

echo "Dashboard: http://127.0.0.1:8000"

if command -v xdg-open >/dev/null 2>&1; then
  xdg-open http://127.0.0.1:8000 >/dev/null 2>&1 || true
fi
