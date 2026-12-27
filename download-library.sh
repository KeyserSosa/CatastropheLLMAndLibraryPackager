#!/bin/bash
# Downloads/updates the offline library (Kiwix ZIM files) into ./library. Resumable.
# Uses the control panel's choices (library-selection.txt), or:  --items-file FILE
exec "$(cd "$(dirname "$0")" && pwd -P)/core/run.sh" library "$@"
