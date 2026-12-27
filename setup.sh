#!/bin/bash
# Installs the apps (Ollama, uv, kiwix-serve) and the AI models. Needs internet.
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" setup "$@"
