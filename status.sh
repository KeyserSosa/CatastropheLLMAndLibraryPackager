#!/bin/bash
# Shows download progress, what's running, and the installed models.
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" status "$@"
