#!/bin/bash
# Downloads free reference PDFs into ./documents (skips ones you have).
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" documents "$@"
