#!/bin/bash
# Starts the OpenCode coding agent on a project, inside the sandbox, using your local models.
#   bash code.sh                 -> works in LocalLLM/workspace
#   bash code.sh ~/Projects/app  -> works in that folder (only that folder)
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" code "$@"
