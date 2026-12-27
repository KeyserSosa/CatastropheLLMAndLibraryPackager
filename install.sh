#!/bin/bash
# ONE SCRIPT TO SET UP EVERYTHING (run it while online; safe to re-run any time).
#   bash install.sh              full setup
#   bash install.sh --no-library skip the big offline library download (~300+ GB)
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" install "$@"
