#!/bin/bash
# Starts the offline services (works with no internet).
#   AI chat -> http://localhost:3000    Library -> http://localhost:8090
#   bash start.sh --library-only   just (re)start the library server
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" start "$@"
