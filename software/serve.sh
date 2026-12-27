#!/bin/bash
# Shares the offline software library with devices on your home network (e.g. Raspberry Pis), read-only.
#   bash software/serve.sh        (Ctrl-C to stop; the control panel's "Share with my network" does the same)
SW="$(cd "$(dirname "$0")" && pwd -P)"
PORT="${1:-8091}"
NAME="$(scutil --get LocalHostName 2>/dev/null || hostname -s).local"
echo "Sharing $SW read-only on your network:"
echo "  Browse:      http://$NAME:$PORT/"
for d in "$SW"/pi/apt/*/; do [ -d "$d" ] && s="$(basename "$d")" && \
  echo "  Pi apt:      echo 'deb [trusted=yes] http://$NAME:$PORT/pi/apt/$s ./' | sudo tee /etc/apt/sources.list.d/localllm.list"; done
echo "  Pi pip:      pip install --no-index --find-links http://$NAME:$PORT/python/wheels/ PACKAGE"
exec python3 -m http.server "$PORT" --bind 0.0.0.0 --directory "$SW"
