"""The Linux sandbox for the AI terminal and the coding agent: bubblewrap (bwrap).

Inside, the AI sees the system read-only, an empty home folder, and only these real folders:
  read + write: its working folder (workspace/ or the project), folders you added in the control
                panel, the AI terminal's own install folder, temp, developer caches
  read only:    LocalLLM/software (offline packages), shell/git settings, its own tools
It can't see the rest of your home (SSH keys, browser data, documents), other users, other drives,
the LocalLLM library/chat database/scripts, or your desktop session (D-Bus, keyring, X11/Wayland).
Network: its own empty network namespace, so no internet and no access to this computer's ports.
The coding agent gets exactly one way out: Ollama, through linux_relay.py.

A profile is a file of NUL-separated bwrap arguments (bwrap reads it with --args FD)."""
import os
import shutil
import subprocess
import sys
import tempfile

from .. import paths

RELAY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "linux_relay.py")
INSIDE_DIR = "/tmp/.localllm"   # inside the sandbox's private /tmp: relay script + socket


def bwrap():
    return shutil.which("bwrap")


def _real(p):
    return os.path.realpath(os.path.expanduser(p))


def allowed_folders():
    out = []
    try:
        for line in open(paths.ALLOWED_FOLDERS):
            line = line.split("#", 1)[0].strip()
            if line and os.path.isdir(line):
                out.append(_real(line))
    except FileNotFoundError:
        pass
    return out


def build_args(mode, workdir, root=None):
    """bwrap arguments (list) for mode 'terminal' or 'agent'."""
    from ..coding import refusal
    H = paths.HOME
    workdir = _real(workdir)
    if workdir != paths.WORKSPACE and refusal(workdir):
        raise ValueError(f"refusing to use {workdir} as the AI's folder")
    internet = paths.sandbox_setting("TERMINAL_INTERNET" if mode == "terminal" else "AGENT_INTERNET") == "yes"

    # The agent dies with its terminal; the AI terminal server must outlive the start.sh that launches it.
    a = (["--die-with-parent"] if mode == "agent" else []) + ["--unshare-all"] + (["--share-net"] if internet else [])
    a += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
    # hide every home folder, other drives and the desktop session (D-Bus, keyring, display sockets)
    hide = ["/home", "/root", "/media", "/mnt", "/run/media", "/run/user", "/srv"]
    if not any(H == h or H.startswith(h + "/") for h in hide):
        hide.append(H)
    if not any(paths.ROOT.startswith(h + "/") for h in hide):
        hide.append(paths.ROOT)   # LocalLLM itself (library, chat data, scripts)
    for h in hide:
        if os.path.isdir(h):
            a += ["--tmpfs", h]
    a += ["--dir", H]

    write = [workdir] + ([_real(root)] if root else []) + [f for f in allowed_folders() if not refusal(f)]
    caches = [".cache", ".npm", ".bun", ".cargo", ".rustup", "go", ".gradle", ".m2", ".local/share/uv"]
    if mode == "agent":
        caches += [".local/share/opencode", ".local/state/opencode", ".config/opencode"]
    read = [".gitconfig", ".gitignore_global", ".config/git", ".bashrc", ".profile", ".bash_profile",
            ".zshrc", ".zshenv", ".zprofile", ".local/bin", ".opencode"]

    for c in caches:
        p = os.path.join(H, c)
        if mode == "agent" and c.endswith("opencode"):
            os.makedirs(p, exist_ok=True)
        a += ["--bind-try", p, p]
    for r in read:
        p = os.path.join(H, r)
        a += ["--ro-bind-try", p, p]
    if os.path.isdir(paths.SOFTWARE):
        a += ["--ro-bind", paths.SOFTWARE, paths.SOFTWARE]
    if mode == "agent" and os.path.exists(paths.OPENCODE_CONFIG):
        a += ["--ro-bind", paths.OPENCODE_CONFIG, paths.OPENCODE_CONFIG]
    for w in write:
        a += ["--bind", w, w]
    a += ["--chdir", workdir]
    return a


def write_profile(mode, out, workdir, root=None):
    try:
        args = build_args(mode, workdir, root)
    except ValueError as e:
        print(f"make-profile: {e}", file=sys.stderr)
        return False
    with open(out, "wb") as f:
        f.write(b"".join(x.encode() + b"\0" for x in args))
    return True


def read_profile(path):
    data = open(path, "rb").read()
    return [x.decode() for x in data.split(b"\0") if x]


def wrap(profile, argv, env_vars, mode="agent"):
    """argv that runs argv in the sandbox. The agent also gets the Ollama relay unless it has internet."""
    b = bwrap() or "bwrap"
    args = read_profile(profile)
    envs = sum((["--setenv", k, str(v)] for k, v in env_vars.items()), [])
    if mode != "agent" or "--share-net" in args:
        return [b, *args, *envs, "--", *argv]
    sockdir = tempfile.mkdtemp(prefix="localllm-relay-")
    inside = [b, *args, *envs,
              "--ro-bind", RELAY, f"{INSIDE_DIR}/relay.py",
              "--bind", sockdir, f"{INSIDE_DIR}/sock",
              "--", "/usr/bin/python3", f"{INSIDE_DIR}/relay.py", "inside", f"{INSIDE_DIR}/sock/ollama.sock",
              "11434", "--", *argv]
    return [sys.executable, RELAY, "outside", sockdir, "--", *inside]


# ------------------------------------------------------------------ self-test
def check(mode=None, root=None, out=print):
    """Proves the sandboxes hold. Returns the number of failed checks (0 = all passed)."""
    from ..util import http_ok, online
    fails = 0
    if not bwrap():
        out("  !! bubblewrap (bwrap) isn't installed: sudo apt install bubblewrap")
        out("  !! 1 sandbox check(s) failed")
        return 1
    H, DIR, W = paths.HOME, paths.ROOT, paths.WORKSPACE
    os.makedirs(W, exist_ok=True)
    is_online = online()
    ollama = http_ok("http://127.0.0.1:11434/api/version")
    probe = f".sandbox-probe-{os.getpid()}"

    def expect(want, argv_fn, desc, cmd):
        nonlocal fails
        try:
            ok = subprocess.run(argv_fn(["/bin/sh", "-c", cmd]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=30).returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        got = "allow" if ok else "block"
        if got == want:
            out(f"  ✓ {desc:<52} ({got})")
        else:
            out(f"  !! {desc:<51} (expected {want}, got {got})")
            fails += 1

    def expect_host_untouched(argv_fn, desc, path):
        nonlocal fails
        try:
            subprocess.run(argv_fn(["/bin/sh", "-c", f"echo x > '{path}'"]), stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except subprocess.TimeoutExpired:
            pass
        if os.path.exists(path):
            os.remove(path)
            out(f"  !! {desc:<51} (expected block, got allow)")
            fails += 1
        else:
            out(f"  ✓ {desc:<52} (block)")

    def one(label, m, troot):
        nonlocal fails
        out(f"  {label}")
        fd, prof = tempfile.mkstemp(prefix="localllm-sb")
        os.close(fd)
        try:
            if not write_profile(m, prof, W, troot):
                out(f"  !! couldn't build the {m} sandbox")
                fails += 1
                return
            argv_fn = lambda cmd: wrap(prof, cmd, {}, mode=m)   # noqa: E731
            r = subprocess.run(argv_fn(["/bin/true"]), capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                out(f"  !! the sandbox couldn't start: {(r.stderr or r.stdout).strip()[:300]}")
                if "ermission" in (r.stderr or "") or "uid map" in (r.stderr or ""):
                    out("     Ubuntu may be blocking unprivileged sandboxes; see sandbox/README.md (Linux)")
                fails += 1
                return
            expect("allow", argv_fn, "create and delete a file in workspace/", f"echo ok > '{W}/{probe}' && rm '{W}/{probe}'")
            expect("allow", argv_fn, "run basic tools (sh, ls, python3/git if present)",
                   "ls / >/dev/null && { command -v git >/dev/null && git --version || true; }")
            # Writes outside the allowed folders land in a throwaway in-memory folder: check the real one.
            expect_host_untouched(argv_fn, "write a file in your home folder", os.path.join(H, probe))
            expect_host_untouched(argv_fn, "write into the LocalLLM scripts folder", os.path.join(DIR, probe))
            if os.path.isdir(os.path.join(H, ".ssh")):
                expect("block", argv_fn, "read your SSH keys (~/.ssh)", f"ls -A '{H}/.ssh' | grep -q .")
            for d, desc in (("Documents", "list your Documents folder"), ("Projects", "list your other projects (~/Projects)")):
                p = os.path.join(H, d)
                if os.path.isdir(p) and os.listdir(p) and not W.startswith(p + "/"):
                    expect("block", argv_fn, desc, f"ls -A '{p}' | grep -q .")
            if os.path.exists(os.path.join(DIR, "webui-data", "webui.db")):
                expect("block", argv_fn, "read the chat database", f"head -c 1 '{DIR}/webui-data/webui.db'")
            if os.path.isdir(paths.LIB) and os.listdir(paths.LIB):
                expect("block", argv_fn, "read the downloaded library files", f"ls -A '{paths.LIB}' | grep -q .")
            bus = f"/run/user/{os.getuid()}/bus"
            if os.path.exists(bus):
                expect("block", argv_fn, "reach your desktop session (D-Bus, keyring)", f"test -S '{bus}'")
            if os.path.isdir(paths.SOFTWARE):
                expect("allow", argv_fn, "read the offline software library", f"ls '{paths.SOFTWARE}' >/dev/null")
                expect("block", argv_fn, "change the offline software library", f"touch '{paths.SOFTWARE}/{probe}'")
            internet_ok = paths.sandbox_setting("TERMINAL_INTERNET" if m == "terminal" else "AGENT_INTERNET") == "yes"
            py = "/usr/bin/python3"
            net = (f"{py} -c \"import socket; socket.create_connection(('pypi.org', 443), 6)\"" if os.path.exists(py)
                   else "curl -s -m 6 -o /dev/null https://pypi.org/simple/")
            if m == "agent":
                if ollama:
                    expect("allow", argv_fn, "reach Ollama on this computer (port 11434)",
                           f"{py} -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:11434/api/version', timeout=5)\"")
                else:
                    out("  ·  Ollama relay not tested (Ollama isn't running right now)")
                expect("block", argv_fn, "reach other services on this computer (chat, port 3000)",
                       f"{py} -c \"import socket; socket.create_connection(('127.0.0.1', 3000), 3)\"")
            if not internet_ok:
                if is_online:
                    expect("block", argv_fn, "reach the internet", net)
                else:
                    out("  ·  internet block not tested (this computer is offline right now)")
        finally:
            os.remove(prof)

    if mode != "agent":
        troot = root or tempfile.mkdtemp(prefix="localllm-troot")
        one("Chat terminal sandbox:", "terminal", troot)
    if mode != "terminal":
        one("Coding agent sandbox:", "agent", None)
    out("  ✓ sandbox checks passed" if fails == 0 else f"  !! {fails} sandbox check(s) failed")
    return fails
