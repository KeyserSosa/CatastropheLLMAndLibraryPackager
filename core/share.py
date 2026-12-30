"""Makes a clean copy of this setup to give to someone: LocalLLM-share.zip on the Desktop.
Leaves out everything personal or huge: chat history and its secret key, library, documents,
workspace, logs, library choices, settings, downloaded tools and software."""
import fnmatch
import os
import zipfile

from . import paths
from .util import human, say

EXCLUDE_DIRS = {"library", "webui-data", "webui-static", "logs", "documents", "workspace", "bin", "__pycache__",
                "LocalLLM.app", ".git", "backup-before-core-refactor"}
EXCLUDE_SOFTWARE = {"brew-cache", "python", "npm", "web", "node", "pi", "arduino", "vscode", "ubuntu", "apps"}
EXCLUDE_FILES = [".webui_secret_key", "library-selection.*", ".DS_Store", "*.zip", "settings.json",
                 ".panel-items.txt", "allowed-folders.txt", "*.pyc", "models.json", "external-ollama.json"]

ALLOWED_FOLDERS_BLANK = """# Folders (besides workspace/) that the AI terminal and coding agent may read AND write.
# One absolute path per line, e.g. /Users/you/Projects/my-app
"""

START_HERE = """LocalLLM — offline AI (chat + coding) + offline library

Mac (Apple Silicon, 32 GB+ memory recommended)
  1. Move this LocalLLM folder somewhere permanent (e.g. your home folder).
  2. Open Terminal, type "bash " (with a space), drag panel.sh from this folder into the window, press Return.
     (Or double-click "Control Panel.command"; if macOS blocks it, right-click it > Open.)
  3. In the control panel that opens: Setup > Run full setup. Needs internet; can take hours.

Linux (Ubuntu 24.04; an NVIDIA graphics card makes the AI fast)
  1. Move this folder somewhere permanent, open a terminal in it and run:  bash install.sh
     (it asks for your password to install system packages and Ollama)
  2. Afterwards open "LocalLLM Control Panel" from your apps, or run: bash panel.sh

Use the Library tab to choose which collections to download (the full set is ~350 GB).
"""


def _skip(rel):
    parts = rel.split(os.sep)
    if parts[0] in EXCLUDE_DIRS or parts[:2] == ["bootcard", "out"]:
        return True
    if parts[0] == "software" and (len(parts) > 2 and parts[1] in EXCLUDE_SOFTWARE or parts[-1] == "manifest.json"):
        return True
    return any(fnmatch.fnmatch(parts[-1], pat) for pat in EXCLUDE_FILES)


def make_share(out=None):
    out = out or os.path.join(paths.HOME, "Desktop", "LocalLLM-share.zip")
    if os.path.exists(out):
        os.remove(out)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for d, dirs, files in os.walk(paths.ROOT):
            rel_d = os.path.relpath(d, paths.ROOT)
            dirs[:] = [x for x in dirs if not _skip(os.path.normpath(os.path.join(rel_d, x)))]
            for f in files:
                rel = os.path.normpath(os.path.join(rel_d, f))
                if _skip(rel):
                    continue
                full = os.path.join(d, f)
                info = zipfile.ZipInfo.from_file(full, os.path.join("LocalLLM", rel))
                with open(full, "rb") as fh:
                    z.writestr(info, fh.read(), zipfile.ZIP_DEFLATED)   # keeps the executable bit
        z.writestr("LocalLLM/allowed-folders.txt", ALLOWED_FOLDERS_BLANK)
        z.writestr("LocalLLM/START HERE.txt", START_HERE)
    say(f"Created {out} ({human(os.path.getsize(out))}). Send it to your friend; they open START HERE.txt.")
    return 0
