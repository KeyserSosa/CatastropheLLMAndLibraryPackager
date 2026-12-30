"""Initialize empty Docker bind roots, then run the application without root."""
import os
import sys
import tempfile


MOUNTS = {
    'panel': ('/data/state', '/data/library', '/data/static'),
    'webui': ('/data/webui', '/data/static'),
}


def identity(name, value):
    if not value.isdecimal() or len(value) > 10 or not 0 < int(value) < 2**31:
        raise SystemExit(f'{name} must be a positive numeric ID below 2147483648')
    return int(value)


def launch(mounts, command):
    uid = identity('APP_UID', os.environ.get('APP_UID', '1000'))
    gid = identity('APP_GID', os.environ.get('APP_GID', '1000'))
    if os.geteuid() == 0:
        for path in mounts:
            try:
                if os.stat(path).st_uid == 0:
                    with os.scandir(path) as entries:
                        if next(entries, None) is None:
                            os.chown(path, uid, gid, follow_symlinks=False)
            except OSError as error:
                raise SystemExit(f'Cannot initialize {path}: {error}. Precreate it for {uid}:{gid}.')
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    if (os.getuid(), os.getgid()) != (uid, gid):
        raise SystemExit('Container user must match APP_UID and APP_GID')
    for path in mounts:
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise SystemExit(f'{path} needs read/write and traversal access for {uid}:{gid}. '
                             'Check host permissions or set APP_UID and APP_GID in .env.')
    os.environ['HOME'] = tempfile.mkdtemp(prefix='app-home-')
    os.execvp(command[0], command)


if __name__ == '__main__':
    launch(MOUNTS[sys.argv[1]], sys.argv[2:])
