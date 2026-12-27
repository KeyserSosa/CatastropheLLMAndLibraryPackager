#!/bin/bash
# Writes a LocalLLM card (micro SD / USB) that boots a PC with an NVIDIA RTX card into the offline AI
# and doubles as an install disk. Build the system image first (bootcard/README.md).
#   bash make-card.sh                         newest image in bootcard/out, pick the card from a list
#   bash make-card.sh --image FILE --disk disk4 [--data library,documents,software,models] [--models card|all|none]
DIR="$(cd "$(dirname "$0")" && pwd -P)"
if [[ " $* " != *" --image "* ]]; then
  IMG="$(ls -t "$DIR"/bootcard/out/LocalLLM-bootcard-*.img.gz 2>/dev/null | grep -v minimal | head -1)"
  [ -z "$IMG" ] && { echo "No system image yet. Build it first: bash bootcard/build-in-docker.sh (Mac) or sudo bash bootcard/build-image.sh (Linux)"; exit 1; }
  set -- --image "$IMG" "$@"
fi
exec "$DIR/core/run.sh" make-card "$@"
