import os

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
HOME = os.path.realpath(os.path.expanduser("~"))

# Per-computer state (chat data, workspace, logs, tools) normally sits inside LocalLLM. On the boot
# card LocalLLM lives on the shared exFAT area, which can't hold Linux permissions or links, so the
# card sets LOCALLLM_STATE to a folder on its Linux system area instead.
STATE = os.path.realpath(os.path.expanduser(os.environ.get("LOCALLLM_STATE") or ROOT))

LOGS = os.path.join(STATE, "logs")
LIB = os.path.join(ROOT, "library")
DOCS = os.path.join(ROOT, "documents")
WORKSPACE = os.path.join(STATE, "workspace")
BIN = os.path.join(STATE, "bin")
SOFTWARE = os.path.join(ROOT, "software")
WEBUI_DATA = os.path.join(STATE, "webui-data")
WEBUI_STATIC = os.path.join(STATE, "webui-static")
MODELS_DIR = os.environ.get("LOCALLLM_MODELS")   # where Ollama keeps models, if we manage it (boot card)
SANDBOX_CONF = os.path.join(ROOT, "sandbox.conf")
ALLOWED_FOLDERS = os.path.join(STATE if STATE != ROOT else ROOT, "allowed-folders.txt")
OPENCODE_CONFIG = os.path.join(ROOT, "opencode.json")
LIBRARY_SELECTION = os.path.join(ROOT, "library-selection.txt")
CLI = os.path.join(ROOT, "localllm.py")

CHAT_PORT, LIBRARY_PORT, OLLAMA_PORT, PANEL_PORT = 3000, 8090, 11434, 8899


def ensure_dirs(*dirs):
    for d in dirs or (LOGS,):
        os.makedirs(d, exist_ok=True)


def sandbox_setting(key, default="no"):
    try:
        for line in open(SANDBOX_CONF):
            line = line.split("#", 1)[0].strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"')
    except FileNotFoundError:
        pass
    return default
