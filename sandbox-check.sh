#!/bin/bash
# Proves the AI sandboxes hold: tries things that must work and things that must be blocked.
# Usage: sandbox-check.sh [terminal TERMINAL_ROOT | agent]   (no argument: both). Exit code 0 = all passed.
DIR="$(cd "$(dirname "$0")" && pwd -P)"
if [ "$(uname -s)" != Darwin ]; then exec "$DIR/core/run.sh" sandbox-check "$@"; fi
exec bash "$DIR/sandbox/check-macos.sh" "$@"
