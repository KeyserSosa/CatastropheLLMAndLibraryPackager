#!/usr/bin/env python3
"""LocalLLM command line. Usually run through the scripts (start.sh, install.sh, ...) or the control
panel, which run it with the right Python. See core/cli.py for the commands."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from core.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
