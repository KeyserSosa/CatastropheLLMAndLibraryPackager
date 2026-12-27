"""Opens a terminal window where brew/pip/uv/npm/arduino-cli use the offline software library
(it runs offline-terminal.command, which you can also double-click)."""
import os

from . import paths
from .platform import current


def _shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


def open_offline_terminal():
    current().open_terminal([f"exec bash {_shq(os.path.join(paths.ROOT, 'offline-terminal.command'))}"],
                            title="Offline installs")
    print("Opened a Terminal window for offline installs.")
    return 0
