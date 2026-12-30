"""Shared helpers: printing + log files, running commands, downloads, ports, process tracking."""
import contextlib
import datetime
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from . import paths


# ------------------------------------------------------------------ output
def say(*a):
    print(*a, flush=True)


def now():
    return datetime.datetime.now().strftime("%a %b %d %H:%M:%S %Y")


class _Tee:
    def __init__(self, a, b):
        self.a, self.b = a, b

    def write(self, s):
        self.a.write(s)
        self.a.flush()
        try:
            self.b.write(s)
            self.b.flush()
        except Exception:
            pass
        return len(s)

    def flush(self):
        self.a.flush()

    def isatty(self):
        return self.a.isatty()

    def fileno(self):
        return self.a.fileno()


@contextlib.contextmanager
def logged(name):
    """Everything printed inside (including output of commands run with run()) also goes to logs/<name>."""
    paths.ensure_dirs()
    f = open(os.path.join(paths.LOGS, name), "a", encoding="utf-8", errors="replace")
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = _Tee(old_out, f)
    sys.stderr = _Tee(old_err, f)
    try:
        yield
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        f.close()


# ------------------------------------------------------------------ environment
def env(extra=None):
    """Environment for child processes: our bin/ and the platform's tool folders on PATH."""
    if os.environ.get("LOCALLLM_COMPOSE") == "1":
        # Executables must come from the image, not the writable state mount.
        return {**os.environ, **(extra or {})}
    from .platform import current
    p = [paths.BIN] + current().extra_paths() + [os.environ.get("PATH", "")]
    e = dict(os.environ, PATH=os.pathsep.join(x for x in p if x))
    e.update(extra or {})
    return e


def which(name):
    return shutil.which(name, path=env()["PATH"])


have = which


# ------------------------------------------------------------------ running commands
def run(cmd, extra_env=None, cwd=None, timeout=None, quiet=False, also_log=None):
    """Runs a command, streaming its output through our stdout (so logged() captures it).
    Returns the exit code (127 if the program doesn't exist, 124 on timeout)."""
    log = open(also_log, "a", encoding="utf-8", errors="replace") if also_log else None
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env(extra_env), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        if not quiet:
            say(f"  !! {cmd[0]} not found")
        return 127
    timed_out = []
    timer = None
    if timeout:
        timer = threading.Timer(timeout, lambda: (timed_out.append(1), p.kill()))
        timer.daemon = True
        timer.start()
    try:
        while True:
            chunk = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
            if not chunk:
                break
            s = chunk.decode("utf-8", "replace")
            if not quiet:
                sys.stdout.write(s)
                sys.stdout.flush()
            if log:
                log.write(s)
        rc = p.wait()
        return 124 if timed_out else rc
    finally:
        if timer:
            timer.cancel()
        if log:
            log.close()


def capture(cmd, extra_env=None, cwd=None, timeout=None):
    """Runs a command quietly; returns (exit code, combined output)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env(extra_env), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def spawn(cmd, log_name, extra_env=None, cwd=None):
    """Starts a long-running background program that keeps going after we exit. Returns the Popen."""
    paths.ensure_dirs()
    log = open(os.path.join(paths.LOGS, log_name), "w")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, cwd=cwd, env=env(extra_env), stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT, **kw)


# ------------------------------------------------------------------ network
def curl_bin():
    return which("curl") or "curl"


def online(url="https://pypi.org/simple/", timeout=3):
    rc, _ = capture([curl_bin(), "-s", "-m", str(timeout), "-o", os.devnull, url], timeout=timeout + 3)
    return rc == 0


def fetch_text(url, timeout=30, retries=3):
    """GET a page with the system curl (uses the OS certificate store). None on failure."""
    rc, out = capture([curl_bin(), "-fsL", "--retry", str(retries), "-m", str(timeout), url],
                      timeout=timeout * (retries + 1) + 10)
    return out if rc == 0 else None


def http_ok(url, timeout=2):
    """For our own local servers (plain http on localhost)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def port_busy(port, host="127.0.0.1"):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def wait(cond, seconds, every=1.0, tick=None):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        if tick:
            tick()
        time.sleep(every)
    return cond()


# ------------------------------------------------------------------ process tracking (pid files)
def _pidfile(name):
    return os.path.join(paths.LOGS, f"{name}.pid")


def write_pid(name, pid=None):
    paths.ensure_dirs()
    with open(_pidfile(name), "w") as f:
        f.write(str(pid or os.getpid()))


def clear_pid(name, pid=None):
    try:
        if pid is None or read_pid(name) == (pid or os.getpid()):
            os.remove(_pidfile(name))
    except (FileNotFoundError, TypeError):
        pass


def read_pid(name):
    try:
        return int(open(_pidfile(name)).read().strip())
    except Exception:
        return None


def alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        rc, out = capture(["tasklist", "/FI", f"PID eq {pid}", "/NH"])
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def pid_running(name):
    pid = read_pid(name)
    return pid if alive(pid) else None


def kill(pid, force=False):
    if not pid:
        return
    try:
        if os.name == "nt":
            capture(["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else []))
        else:
            try:
                os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def disk_free_gb(path):
    return shutil.disk_usage(path).free // (1024 ** 3)


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
