"""Everything that differs between operating systems lives behind current().

macOS is complete. Linux (Ubuntu) and Windows (NVIDIA) are the next phases; until then their
classes say so plainly instead of half-working."""
import sys

_current = None


def current():
    global _current
    if _current is None:
        if sys.platform == "darwin":
            from .macos import MacOS as P
        elif sys.platform.startswith("linux"):
            from .linux import Linux as P
        elif sys.platform == "win32":
            from .windows import Windows as P
        else:
            raise SystemExit(f"Unsupported operating system: {sys.platform}")
        _current = P()
    return _current
