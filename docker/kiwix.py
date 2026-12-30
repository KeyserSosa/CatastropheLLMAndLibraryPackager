"""Serve the collection selected at startup; never serve an empty catalog."""
import os
from pathlib import Path
import signal


def serve_command(folder):
    books = sorted(str(p) for p in folder.glob('*.zim') if not p.is_symlink() and p.is_file())
    if not books:
        return None
    return ['kiwix-serve', '--address', '0.0.0.0', '--port', '8090', *books]


def check_user(uid, gid):
    if not uid or not gid:
        raise SystemExit('Set APP_UID and APP_GID to non-root numeric IDs in .env')


if __name__ == '__main__':
    check_user(os.getuid(), os.getgid())
    command = serve_command(Path('/data/library'))
    if command:
        os.execvp(command[0], command)
    print('Empty library. After adding ZIMs run: docker compose restart kiwix', flush=True)
    signal.pause()
