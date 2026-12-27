#!/bin/bash
# Builds the boot card image on a Mac (or anywhere with Docker): runs build-image.sh inside an
# Ubuntu container. Needs Docker Desktop (or OrbStack / Colima) and ~60 GB free disk.
# On Apple Silicon the container runs as x86-64 under emulation: expect 1-3 hours.
#   bash bootcard/build-in-docker.sh [--minimal]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
SRC="$(cd "$HERE/.." && pwd -P)"
command -v docker >/dev/null || { echo "Docker isn't installed. Install Docker Desktop (or OrbStack), then run this again."; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start Docker Desktop, then run this again."; exit 1; }
mkdir -p "$HERE/out"
# only the LocalLLM code goes into the build (not your library, chats or settings)
bash "$SRC/core/run.sh" share "$HERE/out/.localllm-src.zip" >/dev/null
docker run --rm --privileged --platform linux/amd64 -v "$HERE/out:/out" ubuntu:24.04 bash -c '
  set -e; apt-get update -q >/dev/null && apt-get install -y -q python3 unzip >/dev/null
  mkdir /build && cd /build && unzip -q /out/.localllm-src.zip
  bash /build/LocalLLM/bootcard/build-image.sh --out /out "$@"' _ "$@"
rm -f "$HERE/out/.localllm-src.zip"
echo "Image is in $HERE/out"
