#!/bin/bash
# Periodic sync: newer library releases + model updates. Safe to run any time.
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" sync "$@"
