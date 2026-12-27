#!/usr/bin/env python3
"""Lets the sandboxed coding agent reach Ollama while it has no network at all.

The sandbox has its own empty network (no internet, no access to this computer's ports). This
relays exactly one thing across: Ollama.
  outside:  python3 linux_relay.py outside SOCKDIR -- bwrap ... python3 /run/localllm/relay.py inside ... -- CMD
            listens on SOCKDIR/ollama.sock and forwards each connection to 127.0.0.1:11434, then runs bwrap.
  inside:   python3 relay.py inside SOCK PORT -- CMD
            listens on 127.0.0.1:PORT inside the sandbox, forwards to SOCK, then runs CMD.
Standard library only; the inside half runs with the system's /usr/bin/python3."""
import os
import signal
import socket
import subprocess
import sys
import threading


def _pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _serve(listener, connect):
    while True:
        try:
            client, _ = listener.accept()
        except OSError:
            return
        try:
            upstream = connect()
        except OSError:
            client.close()
            continue
        for a, b in ((client, upstream), (upstream, client)):
            threading.Thread(target=_pipe, args=(a, b), daemon=True).start()


def _run(cmd):
    p = subprocess.Popen(cmd)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda s, f: p.send_signal(s))
    return p.wait()


def main(argv):
    if "--" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    cut = argv.index("--")
    head, cmd = argv[:cut], argv[cut + 1:]
    if head[0] == "outside":
        sockdir = head[1]
        path = os.path.join(sockdir, "ollama.sock")
        lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        lst.bind(path)
        os.chmod(path, 0o600)
        lst.listen(64)
        threading.Thread(target=_serve, args=(lst, lambda: socket.create_connection(("127.0.0.1", 11434))),
                         daemon=True).start()
        try:
            return _run(cmd)
        finally:
            lst.close()
            try:
                os.remove(path)
                os.rmdir(sockdir)
            except OSError:
                pass
    if head[0] == "inside":
        sock, port = head[1], int(head[2])

        def connect():
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(sock)
            return s

        lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lst.bind(("127.0.0.1", port))
        lst.listen(64)
        threading.Thread(target=_serve, args=(lst, connect), daemon=True).start()
        return _run(cmd)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
