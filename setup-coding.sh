#!/bin/bash
# One-time (needs internet): offline coding agent + sandboxed AI terminal, proven to work offline.
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" coding-setup "$@"
