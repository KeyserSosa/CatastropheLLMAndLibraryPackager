#!/bin/bash
# Double-click: opens a Terminal where brew/pip/uv/npm/arduino-cli install from the offline software library.
DIR="$(cd "$(dirname "$0")" && pwd -P)"
cd "$DIR/workspace" 2>/dev/null || cd "$DIR"
clear
source "$DIR/software/offline-env.sh"
echo "This window installs from LocalLLM's offline software library:"
echo "  pip install NAME   uv pip install NAME   npm install NAME   brew install NAME   arduino-cli ..."
echo "Other Terminal windows are unaffected. Close this window to go back to normal."
echo
exec "${SHELL:-/bin/zsh}" -i
