"""Install the Offline Library link in Open WebUI's static loader."""
import json
from pathlib import Path


def install(static, addon_path, library_port=None):
    addon = Path(addon_path).read_text()
    if library_port is not None:
        port = str(library_port)
        if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1 <= int(port) <= 65535):
            raise ValueError("Invalid LIBRARY_PORT")
        addon = addon.replace("/* library origin */ null", json.dumps(f"http://localhost:{int(port)}/"))

    loader = Path(static) / "loader.js"
    current = loader.read_text() if loader.exists() else ""
    begin, end = "/* >>> LocalLLM sidebar link >>> */", "/* <<< LocalLLM sidebar link <<< */"
    before, _, rest = current.partition(begin)
    current = before + rest.partition(end)[2]
    loader.write_text(f"{current.rstrip()}\n{begin}\n{addon}\n{end}\n")
