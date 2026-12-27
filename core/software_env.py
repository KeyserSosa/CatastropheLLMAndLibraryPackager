"""Points brew/pip/uv/npm/arduino-cli at the offline software library (software/).
Same settings as software/offline-env.sh, for programs we start ourselves (the coding agent) and for
the AI terminal's shell startup files. Nothing here changes the rest of the computer."""
import os

from . import paths

SW = paths.SOFTWARE


def env(offline):
    e = {
        "HOMEBREW_CACHE": os.path.join(SW, "brew-cache"), "HOMEBREW_NO_AUTO_UPDATE": "1",
        "HOMEBREW_NO_INSTALL_CLEANUP": "1",
        "UV_PYTHON_INSTALL_DIR": os.path.join(SW, "python", "pythons"),
        "PIP_FIND_LINKS": f"{os.path.join(SW, 'python', 'wheels')} {os.path.join(SW, 'python', 'sdists')}",
        "UV_FIND_LINKS": os.path.join(SW, "python", "wheels"),
        "npm_config_cache": os.path.join(SW, "npm", "cache"),
        "LOCALLLM_SOFTWARE": SW,
    }
    if offline:
        e.update({"PIP_NO_INDEX": "1", "UV_OFFLINE": "1", "npm_config_offline": "true"})
    else:
        e["npm_config_prefer_offline"] = "true"
    return e


def available():
    return os.path.isdir(os.path.join(SW, "python", "wheels")) or os.path.isdir(os.path.join(SW, "npm")) \
        or os.path.isdir(os.path.join(SW, "brew-cache"))


def shell_rc(force_offline=True):
    script = os.path.join(SW, "offline-env.sh")
    q = "'" + script.replace("'", "'\\''") + "'"
    force = "export LOCALLLM_FORCE_OFFLINE=1\n" if force_offline else ""
    return ("# LocalLLM offline software: installs (pip, uv, npm, arduino-cli) use the local copies in\n"
            "# LocalLLM/software/. Managed by LocalLLM; delete this comment line to keep your own edits.\n"
            f"{force}[ -f {q} ] && . {q} >/dev/null 2>&1\n")
