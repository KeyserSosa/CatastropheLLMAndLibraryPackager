#!/bin/bash
# Schedules sync.sh on the 1st of each month at 3:17 am.  Undo: bash install-monthly-sync.sh off
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" schedule "${1:-on}"
