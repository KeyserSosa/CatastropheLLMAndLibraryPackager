#!/bin/bash
# Makes a clean copy of this setup for a friend: LocalLLM-share.zip on your Desktop.
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" share "$@"
