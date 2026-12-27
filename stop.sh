#!/bin/bash
# Stops the library and chat servers (Ollama keeps running).
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" stop "$@"
