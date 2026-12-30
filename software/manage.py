#!/usr/bin/env python3
"""Offline software library: download, remove, check and install the bundles in software-catalog.json.

  manage.py fetch ID [ID...]     download (or refresh to the newest version)
  manage.py remove ID [ID...]    delete the downloaded copy
  manage.py install ID           install on this computer from the offline copy (works without internet)
  manage.py status               JSON status for the control panel

Ubuntu APT fetch/status/remove: LOCALLLM_UBUNTU_TARGET=24.04 (default) or 26.04.
Install uses the destination Ubuntu release; an explicit target must match.

Everything lives in LocalLLM/software/. `source software/offline-env.sh` makes brew, pip, uv, npm and
arduino-cli use these offline copies. Standard library only.
"""
import atexit
from email.parser import Parser
import glob
import gzip
import hashlib
import json
import lzma
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from urllib.parse import unquote, urlsplit

SW = os.path.dirname(os.path.abspath(__file__))
HERE = os.path.dirname(SW)
CATALOG = os.path.join(HERE, "software-catalog.json")
MANIFEST = os.path.join(SW, "manifest.json")
BREW_CACHE = os.path.join(SW, "brew-cache")
PYTHONS = os.path.join(SW, "python", "pythons")
WHEELS = os.path.join(SW, "python", "wheels")
SDISTS = os.path.join(SW, "python", "sdists")
NPM_CACHE = os.path.join(SW, "npm", "cache")
WEB = os.path.join(SW, "web")
ARD = os.path.join(SW, "arduino")
ARD_CFG = os.path.join(ARD, "arduino-cli.yaml")
PI = os.path.join(SW, "pi")
VSX = os.path.join(SW, "vscode", "extensions")
HOME = os.path.expanduser("~")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) LocalLLM-offline-library"
IS_MAC, IS_LINUX = sys.platform == "darwin", sys.platform.startswith("linux")
TOOLS = os.path.join(SW, "tools")            # private copies of helper tools (nothing installed system-wide)
UBUNTU = os.path.join(SW, "ubuntu")          # offline apt repositories for Ubuntu PCs
APPS = os.path.join(SW, "apps")              # AppImages / .deb / app downloads for Linux
NODE_HOST = os.path.join(SW, "node", "host")  # Node.js for this computer (used for npm downloads)

ENV = dict(os.environ)
ENV["PATH"] = ":".join([os.path.join(TOOLS, "bin"), os.path.join(NODE_HOST, "bin"), "/opt/homebrew/bin", "/usr/local/bin",
                        os.path.join(HOME, ".local/bin"), ENV.get("PATH", "/usr/bin:/bin")])
BREW_ENV = dict(ENV, HOMEBREW_CACHE=BREW_CACHE, HOMEBREW_NO_INSTALL_CLEANUP="1", HOMEBREW_NO_ENV_HINTS="1")

# Python targets: (label, python versions, platform tags)
MAC_TAGS = [f"macosx_{v}_0_arm64" for v in (15, 14, 13, 12, 11)] + ["macosx_10_9_universal2", "macosx_10_13_universal2"]
PI_TAGS = [f"manylinux_2_{v}_aarch64" for v in (39, 38, 36, 35, 34, 31, 28, 27, 26, 17)] + ["manylinux2014_aarch64", "linux_aarch64"]
PC_TAGS = [f"manylinux_2_{v}_x86_64" for v in (39, 38, 36, 35, 34, 31, 28, 27, 26, 17, 12, 5)] + ["manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64", "linux_x86_64"]
# Every target, so the same library works on the Mac, a Linux PC (or the boot card) and a Raspberry Pi
PY_TARGETS = [("Mac", ["3.12", "3.13"], MAC_TAGS), ("Linux PC", ["3.11", "3.12", "3.13"], PC_TAGS),
              ("Raspberry Pi", ["3.11", "3.13"], PI_TAGS)]


# ------------------------------------------------------------------ basics
def say(msg):
    print(msg, flush=True)


def run(cmd, env=None, cwd=None, quiet=False):
    """Runs a command, streaming its output. Returns the exit code."""
    try:
        p = subprocess.Popen(cmd, env=env or ENV, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    except FileNotFoundError:
        say(f"  !! {cmd[0]} is not installed")
        return 127
    with p:
        for line in p.stdout:
            if not quiet:
                print("     " + line.rstrip(), flush=True)
    return p.returncode


def out(cmd, env=None):
    try:
        return subprocess.run(cmd, env=env or ENV, capture_output=True, text=True, timeout=300).stdout.strip()
    except Exception:
        return ""


def which(cmd):
    return shutil.which(cmd, path=ENV["PATH"])


def have(cmd):
    return shutil.which(cmd, path=ENV["PATH"]) is not None


def online():
    return any(subprocess.run(["curl", "-s", "-m", "5", "-o", os.devnull, u], capture_output=True).returncode == 0
               for u in ("https://pypi.org/simple/", "https://github.com/"))


def fetch_url(url, dest, resume=True):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    cmd = ["curl", "-fL", "--retry", "5", "--retry-delay", "5", "-A", UA, "-o", dest + ".part"]
    if resume:
        cmd[1:1] = ["-C", "-"]
    cmd.append(url)
    if subprocess.run(cmd + ["-s", "-S"]).returncode == 0:
        os.replace(dest + ".part", dest)
        return True
    return False


def url_text(url):
    p = subprocess.run(["curl", "-fsL", "-m", "60", "-A", UA, url], capture_output=True)
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


def url_bytes(url):
    p = subprocess.run(["curl", "-fsL", "-m", "300", "-A", UA, url], capture_output=True)
    return p.stdout if p.returncode == 0 else None


def sudo(cmd):
    """Runs a command as root (asks for the password in a terminal; from the control panel it only
    works if sudo doesn't need one)."""
    if os.geteuid() == 0:
        return run(cmd, ENV)
    if sys.stdin.isatty():
        return subprocess.call(["sudo", *cmd])
    rc = run(["sudo", "-n", *cmd], ENV)
    if rc != 0:
        say("  !! needs your password: run this from a terminal instead:  python3 software/manage.py install ...")
    return rc


def select_asset(assets, rx):
    return next((a for a in assets if rx.search(a["name"])), None)


def github_asset(repo, pattern):
    """The latest release's download whose file name matches the regex, or None.
    Uses the GitHub API, or the release web page if the API refuses (rate limits)."""
    rx = re.compile(pattern)
    data = url_text(f"https://api.github.com/repos/{repo}/releases/latest")
    try:
        assets = json.loads(data)["assets"]
        return select_asset(assets, rx)
    except Exception:
        pass
    final = out(["curl", "-sIL", "-o", os.devnull, "-w", "%{url_effective}", "-A", UA,
                 f"https://github.com/{repo}/releases/latest"])
    tag = final.rsplit("/tag/", 1)[1] if final and "/tag/" in final else None
    page = url_text(f"https://github.com/{repo}/releases/expanded_assets/{tag}") if tag else None
    for href in re.findall(r'href="(/[^"]+/releases/download/[^"]+)"', page or ""):
        name = href.rsplit("/", 1)[1]
        if rx.search(name):
            return {"name": name, "browser_download_url": "https://github.com" + href}
    return None


def du(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def load_catalog():
    with open(CATALOG) as f:
        return json.load(f)


def load_manifest():
    try:
        with open(MANIFEST) as f:
            return json.load(f)
    except Exception:
        return {}


def save_manifest(m):
    os.makedirs(SW, exist_ok=True)
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w") as f:
        json.dump(m, f, indent=1)
    os.replace(tmp, MANIFEST)


def item_by_id(i):
    for it in load_catalog()["items"]:
        if it["id"] == i:
            return it
    raise SystemExit(f"Unknown bundle: {i}")


# ------------------------------------------------------------------ Homebrew
def brew_cached_paths(item):
    paths = []
    for f in item["params"].get("formulae", []):
        p = out(["brew", "--cache", f], BREW_ENV)
        if p:
            paths.append(p)
    for c in item["params"].get("casks", []):
        p = out(["brew", "--cache", "--cask", c], BREW_ENV)
        if p:
            paths.append(p)
    return paths


def fetch_brew(item, rec):
    if not have("brew"):
        return ["Homebrew isn't installed (run setup first)"]
    errs = []
    run(["brew", "update", "--quiet"], BREW_ENV, quiet=True)
    for f in item["params"].get("formulae", []):
        say(f"  · {f} (with dependencies)")
        if run(["brew", "fetch", "--deps", "--retry", f], BREW_ENV, quiet=True) != 0:
            errs.append(f"brew fetch {f} failed")
    for c in item["params"].get("casks", []):
        say(f"  · {c} (app)")
        if run(["brew", "fetch", "--cask", "--retry", c], BREW_ENV, quiet=True) != 0:
            errs.append(f"brew fetch --cask {c} failed")
    rec["paths"] = [p for p in brew_cached_paths(item) if os.path.exists(p)]
    rec["bytes"] = sum(du(p) for p in rec["paths"])
    return errs


def remove_brew(item, rec):
    for p in rec.get("paths", []) or brew_cached_paths(item):
        if os.path.exists(p):
            os.remove(p)


def install_brew(item):
    env = dict(BREW_ENV, HOMEBREW_NO_AUTO_UPDATE="1")
    rc = 0
    if item["params"].get("formulae"):
        rc |= run(["brew", "install", *item["params"]["formulae"]], env)
    for c in item["params"].get("casks", []):
        rc |= run(["brew", "install", "--cask", c], env)
    return rc


# ------------------------------------------------------------------ Python
def relocate_python_links(root):
    root = Path(root).resolve()
    for link in root.glob("cpython-*"):
        if not link.is_symlink() or not re.fullmatch(r"cpython-3\.\d+-.+", link.name):
            continue
        target = Path(os.readlink(link))
        if target.is_absolute() and target.resolve().parent == root and target.is_dir():
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                replacement = Path(tmp) / "alias"
                replacement.symlink_to(target.resolve().name)
                replacement.replace(link)


def fetch_uv_python(item, rec):
    if not have("uv"):
        return ["uv isn't installed (run setup first)"]
    env = dict(ENV, UV_PYTHON_INSTALL_DIR=PYTHONS)
    os.makedirs(PYTHONS, exist_ok=True)
    rc = run(["uv", "python", "install", *item["params"]["versions"]], env)
    if rc == 0:
        relocate_python_links(PYTHONS)
    rec["bytes"] = du(PYTHONS)
    return [] if rc == 0 else ["uv python install failed"]


def remove_uv_python(item, rec):
    shutil.rmtree(PYTHONS, ignore_errors=True)


def pip_download(args):
    return run(["uvx", "--quiet", "--from", "pip", "pip", "download", "--disable-pip-version-check", *args], ENV, quiet=True)


def wheel_requirements(packages):
    # Cross-downloads need bare names: pip evaluates markers on the downloader.
    pi = 'sys_platform == "linux" and platform_machine in "aarch64 armv7l armv6l"'
    return [f"{p}; {pi}" if p == "rpi-lgpio" else p for p in packages]


def verify_native_wheels(python, requirements, dest):
    # Do not let configured find-links, caches or seeded packages hide missing wheels.
    env = {k: v for k, v in ENV.items() if not k.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    with tempfile.TemporaryDirectory() as tmp:
        if run([python, "-I", "-m", "venv", tmp], env):
            return "could not create verification environment"
        pip = [os.path.join(tmp, "bin", "python"), "-I", "-m", "pip", "--disable-pip-version-check"]
        if run(pip + ["install", "--no-index", "--no-cache-dir", "--only-binary=:all:",
                      "--ignore-installed", "--find-links", dest, *requirements], env):
            return "offline wheel install failed"
        if run(pip + ["check"], env):
            return "offline pip check failed"


def build_native_wheels(python, requirements, dest):
    with tempfile.TemporaryDirectory() as tmp:
        if run([python, "-I", "-m", "venv", tmp]):
            return "could not create build environment"
        env = dict(ENV, PATH=os.path.join(tmp, "bin") + os.pathsep + ENV["PATH"], VIRTUAL_ENV=tmp)
        if run([os.path.join(tmp, "bin", "python"), "-I", "-m", "pip", "wheel",
                "--disable-pip-version-check", "--prefer-binary", "--wheel-dir", dest, *requirements], env):
            return "pip wheel failed"
    return verify_native_wheels(python, requirements, dest)


def fetch_native_wheels(version, packages):
    """Build one Linux PC bundle. Return an error string or None."""
    root = Path(PYTHONS).resolve()
    python = root / f"cpython-{version}-linux-x86_64-gnu" / "bin" / f"python{version}"
    if not python.is_file() or root not in python.resolve().parents:
        return f"fetch python-runtimes first (missing standalone Python {version})"
    os.makedirs(WHEELS, exist_ok=True)
    return build_native_wheels(python, wheel_requirements(packages), WHEELS)


def fetch_wheels(item, rec):
    if not have("uvx"):
        return ["uv isn't installed (run setup first)"]
    os.makedirs(WHEELS, exist_ok=True)
    os.makedirs(SDISTS, exist_ok=True)
    before = set(os.listdir(WHEELS)) | {"sdists/" + x for x in os.listdir(SDISTS)}
    pkgs = item["params"]["packages"]
    errs = []
    with open(os.path.join(SW, "python", f"{item['id']}.txt"), "w") as f:
        f.write("\n".join(wheel_requirements(pkgs)) + "\n")
    for label, versions, tags in PY_TARGETS:
        plat = sum((["--platform", t] for t in tags), [])
        for v in versions:
            say(f"  · {label}, Python {v}")
            if tags == PC_TAGS and IS_LINUX and platform.machine() == "x86_64":
                error = fetch_native_wheels(v, pkgs)
                if error:
                    errs.append(f"{label}, Python {v}: {error}")
                continue
            base = ["--dest", WHEELS, "--only-binary=:all:", "--python-version", v, "--implementation", "cp", *plat]
            if pip_download(base + pkgs) == 0:
                continue
            for p in pkgs:  # one package without a wheel shouldn't sink the rest
                if pip_download(base + [p]) != 0:
                    if pip_download(["--dest", SDISTS, "--no-deps", "--no-binary", ":all:", p]) == 0:
                        say(f"    {p}: no ready-made package for {label} {v}; saved source (needs compiling)")
                    else:
                        errs.append(f"{p} ({label}, Python {v})")
    after = set(os.listdir(WHEELS)) | {"sdists/" + x for x in os.listdir(SDISTS)}
    rec["files"] = sorted((set(rec.get("files", [])) | (after - before)) & after)
    rec["bytes"] = sum(os.path.getsize(_wheel_path(x)) for x in rec["files"])
    return errs[:20]


def _wheel_path(name):
    return os.path.join(SDISTS, name[7:]) if name.startswith("sdists/") else os.path.join(WHEELS, name)


def remove_wheels(item, rec):
    others = set()
    for k, v in load_manifest().items():
        if k != item["id"]:
            others |= set(v.get("files", []))
    for x in rec.get("files", []):
        if x not in others and os.path.exists(_wheel_path(x)):
            os.remove(_wheel_path(x))
    try:
        os.remove(os.path.join(SW, "python", f"{item['id']}.txt"))
    except FileNotFoundError:
        pass


# ------------------------------------------------------------------ Node / npm / web files
NODE_PLAT = {"darwin": "darwin-arm64", "linux": "linux-x64"}


def _node_lts():
    idx = url_text("https://nodejs.org/dist/index.json")
    if not idx:
        return None
    lts = next((r for r in json.loads(idx) if r.get("lts")), None)
    return lts["version"] if lts else None


def _host_node_platform():
    return NODE_PLAT["darwin" if IS_MAC else "linux"]


def _fetch_node_tarball(v, plat, keep_glob, *, install_host=False):
    name = f"node-{v}-{plat}.tar.xz" if plat.startswith("linux") else f"node-{v}-{plat}.tar.gz"
    dest = os.path.join(SW, "node", name)
    if os.path.exists(dest):
        if install_host and not _install_host_node(dest, v, plat):
            return None
        return dest

    url = f"https://nodejs.org/dist/{v}/{name}"
    if plat == _host_node_platform():
        parent = os.path.dirname(dest)
        os.makedirs(parent, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            staged = os.path.join(tmp, name)
            if not fetch_url(url, staged):
                return None
            if not _install_host_node(staged, v, plat, validate_only=True):
                return None
            try:
                os.replace(staged, dest)
            except OSError:
                return None
        if install_host and not _install_host_node(dest, v, plat):
            return None
    elif not fetch_url(url, dest):
        return None
    for old in glob.glob(os.path.join(SW, "node", keep_glob)):
        if old != dest:
            os.remove(old)
    return dest


def ensure_host_node(v=None):
    """Node.js for this computer, kept inside software/node/host (nothing installed system-wide)."""
    if have("npm") and not os.path.isdir(NODE_HOST):
        return True
    if os.path.exists(os.path.join(NODE_HOST, "bin", "npm")):
        return True
    plat = _host_node_platform()
    v = v or _node_lts()
    if not plat or not v:
        return False
    return bool(_fetch_node_tarball(v, plat, f"node-*-{plat}.tar.*", install_host=True))


def _install_host_node(tb, v, plat, *, validate_only=False):
    if not hasattr(tarfile, "data_filter"):
        return False
    parent = os.path.dirname(NODE_HOST)
    try:
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            with tarfile.open(tb, "r:*") as archive:
                try:
                    archive.extractall(tmp, filter="data")
                except (KeyError, ValueError):  # Missing hard-link target or invalid path.
                    return False
            name = f"node-{v}-{plat}"
            inner = os.path.join(tmp, name)
            if os.listdir(tmp) != [name] or os.path.islink(inner) or not os.path.isdir(inner):
                return False
            # Check relative links under the installed name before touching the live tree.
            staged = os.path.join(tmp, os.path.basename(NODE_HOST))
            os.replace(inner, staged)

            # The data filter confines links to tmp, but only staged is installed.
            def scan_failed(error):
                raise error

            root = os.path.realpath(staged)
            for directory, dirs, files in os.walk(root, onerror=scan_failed):
                for entry in dirs + files:
                    path = os.path.join(directory, entry)
                    if os.path.islink(path):
                        target = os.path.realpath(path, strict=True)
                        if os.path.commonpath((root, target)) != root:
                            return False
            for tool in ("node", "npm"):
                path = os.path.join(staged, "bin", tool)
                if not os.path.isfile(path) or not os.access(path, os.X_OK):
                    return False

            if validate_only:
                return True

            # Keep the backup outside staging so even a failed rollback preserves it.
            backup = None
            if os.path.lexists(NODE_HOST):
                if os.path.islink(NODE_HOST) or not os.path.isdir(NODE_HOST):
                    return False
                backup = tempfile.mkdtemp(dir=parent)
                os.replace(NODE_HOST, backup)
            try:
                os.replace(staged, NODE_HOST)
            except OSError:
                if backup:
                    os.replace(backup, NODE_HOST)
                raise
            if backup:
                shutil.rmtree(backup, ignore_errors=True)
            return True
    except (tarfile.TarError, OSError, EOFError, lzma.LZMAError):
        return False


def fetch_node(item, rec):
    errs = []
    v = _node_lts()
    if not v:
        return ["couldn't read nodejs.org release list"]
    if IS_MAC and have("brew"):   # so `brew install node` works offline too (doesn't install it)
        say("  · Node.js for Homebrew")
        if run(["brew", "fetch", "--deps", "--retry", "node"], BREW_ENV, quiet=True) != 0:
            errs.append("brew fetch node failed")
    say(f"  · Node.js {v} LTS for this computer (kept in software/node/host)")
    host_ready = ensure_host_node(v)
    if not host_ready:
        errs.append("Node.js for this computer: download failed")
    for label, plat in (("Linux PCs", "linux-x64"), ("Raspberry Pi", "linux-arm64"), ("Macs", "darwin-arm64")):
        if not host_ready and plat == _host_node_platform():
            continue
        say(f"  · Node.js {v} LTS for {label}")
        if not _fetch_node_tarball(v, plat, f"node-*-{plat}.tar.*"):
            errs.append(f"Node.js for {label}: download failed")
    rec["bytes"] = du(os.path.join(SW, "node")) + (sum(du(p) for p in [out(["brew", "--cache", "node"], BREW_ENV)] if p and os.path.exists(p)) if IS_MAC and have("brew") else 0)
    return errs


def install_node(item):
    if IS_MAC and have("brew"):
        return run(["brew", "install", "node"], dict(BREW_ENV, HOMEBREW_NO_AUTO_UPDATE="1"))
    tb = sorted(glob.glob(os.path.join(SW, "node", "node-*-linux-x64.tar.xz")))
    if not tb:
        say("  !! no Node.js download for Linux PCs yet (Refresh this bundle while online)")
        return 1
    say("  · installing Node.js into /usr/local (asks for your password)")
    return sudo(["tar", "-xJf", tb[-1], "-C", "/usr/local", "--strip-components=1"])


def remove_node(item, rec):
    shutil.rmtree(os.path.join(SW, "node"), ignore_errors=True)


def npm_install(pkgs, cwd):
    if not have("npm") and not ensure_host_node():
        say("  !! npm isn't available and Node.js couldn't be downloaded")
        return 1
    os.makedirs(NPM_CACHE, exist_ok=True)
    run(["npm", "init", "-y"], ENV, cwd=cwd, quiet=True)
    return run(["npm", "install", "--cache", NPM_CACHE, "--prefer-online", "--no-audit", "--no-fund", "--ignore-scripts", *pkgs], ENV, cwd=cwd, quiet=True)


def fetch_npm(item, rec):
    if not have("npm"):
        return ["npm isn't installed: download the Node.js bundle first"]
    errs = []
    with tempfile.TemporaryDirectory() as d:
        say(f"  · {len(item['params']['packages'])} packages and their dependencies")
        if npm_install(item["params"]["packages"], d) != 0:
            for p in item["params"]["packages"]:
                with tempfile.TemporaryDirectory() as d2:
                    if npm_install([p], d2) != 0:
                        errs.append(p)
    rec["bytes"] = du(NPM_CACHE)
    rec["note"] = "shared npm cache"
    return errs


def remove_npm(item, rec):
    still = [k for k, v in load_manifest().items() if k != item["id"] and v.get("note") == "shared npm cache" and v.get("ok")]
    if not still:
        shutil.rmtree(NPM_CACHE, ignore_errors=True)


def fetch_web_static(item, rec):
    if not have("npm"):
        return ["npm isn't installed: download the Node.js bundle first"]
    errs = []
    files = item["params"]["files"]
    with tempfile.TemporaryDirectory() as d:
        npm_install(list(files), d)
        for pkg, paths in files.items():
            for rel in paths:
                src = os.path.join(d, "node_modules", pkg, rel)
                dst = os.path.join(WEB, pkg.strip("@").replace("/", "-"), os.path.basename(rel))
                if os.path.exists(src):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                else:
                    errs.append(f"{pkg}/{rel}")
    links = "".join(f'<li><a href="{os.path.relpath(p, WEB)}">{os.path.relpath(p, WEB)}</a></li>'
                    for p in sorted(glob.glob(os.path.join(WEB, "*", "*"))))
    with open(os.path.join(WEB, "index.html"), "w") as f:
        f.write(f"<!doctype html><meta charset=utf-8><title>Offline web libraries</title><h1>Offline web libraries</h1>"
                f"<p>Copy these files next to your page and link them with a relative path.</p><ul>{links}</ul>")
    rec["bytes"] = du(WEB)
    return errs


def remove_web_static(item, rec):
    shutil.rmtree(WEB, ignore_errors=True)


# ------------------------------------------------------------------ plain URL (Pi OS images)
def fetch_url_item(item, rec):
    url, dest_dir = item["params"]["url"], os.path.join(SW, item["params"]["dest"])
    final = out(["curl", "-sIL", "-o", "/dev/null", "-w", "%{url_effective}", "-A", UA, url])
    if not final or final == url:
        return ["couldn't find the latest release"]
    name = final.rsplit("/", 1)[-1]
    dest = os.path.join(dest_dir, name)
    if os.path.exists(dest):
        say(f"  ✓ already have the latest: {name}")
    else:
        say(f"  · {name}")
        if not fetch_url(final, dest):
            return ["download failed"]
        sha = url_text(final + ".sha256")
        if sha:
            want = sha.split()[0]
            h = hashlib.sha256()
            with open(dest, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != want:
                os.remove(dest)
                return ["checksum didn't match; deleted the download, try again"]
            say("  ✓ checksum verified")
        for old in rec.get("paths", []):
            if old != dest and os.path.exists(old):
                os.remove(old)
    rec["paths"] = [dest]
    rec["bytes"] = du(dest)
    return []


def remove_url_item(item, rec):
    for p in rec.get("paths", []):
        if os.path.exists(p):
            os.remove(p)


# ------------------------------------------------------------------ Pico
def git_sync(url, dest):
    if os.path.isdir(os.path.join(dest, ".git")):
        return run(["git", "-C", dest, "pull", "--ff-only", "--recurse-submodules"], ENV, quiet=True) == 0 and \
               run(["git", "-C", dest, "submodule", "update", "--init", "--recursive"], ENV, quiet=True) == 0
    return run(["git", "clone", "--depth", "1", "--recurse-submodules", "--shallow-submodules", url, dest], ENV, quiet=True) == 0


def fetch_pico(item, rec):
    errs = []
    base = os.path.join(PI, "pico")
    os.makedirs(base, exist_ok=True)
    for name, url in [("pico-sdk", "https://github.com/raspberrypi/pico-sdk"), ("pico-examples", "https://github.com/raspberrypi/pico-examples")]:
        say(f"  · {name}")
        if not git_sync(url, os.path.join(base, name)):
            errs.append(f"{name} download failed")
    if have("brew"):
        say("  · picotool")
        run(["brew", "fetch", "--deps", "--retry", "picotool"], BREW_ENV, quiet=True)
    fw = os.path.join(base, "micropython")
    os.makedirs(fw, exist_ok=True)
    for board in item["params"]["boards"]:
        page = url_text(f"https://micropython.org/download/{board}/")
        links = re.findall(r'href="(/resources/firmware/' + re.escape(board) + r'-\d{8}-v[\d.]+\.uf2)"', page or "")
        if not links:
            errs.append(f"MicroPython for {board}: no release found")
            continue
        rel = links[0]
        dest = os.path.join(fw, rel.rsplit("/", 1)[-1])
        say(f"  · MicroPython for {board}: {os.path.basename(dest)}")
        if not os.path.exists(dest) and fetch_url("https://micropython.org" + rel, dest):
            for old in glob.glob(os.path.join(fw, board + "-*.uf2")):
                if old != dest:
                    os.remove(old)
    rec["bytes"] = du(base)
    return errs


def remove_pico(item, rec):
    shutil.rmtree(os.path.join(PI, "pico"), ignore_errors=True)


# ------------------------------------------------------------------ Raspberry Pi apt repository
def parse_packages(text, base_url):
    pkgs = {}
    for stanza in text.split("\n\n"):
        if not stanza.strip():
            continue
        fields, key = {}, None
        for line in stanza.splitlines():
            if line.startswith((" ", "\t")) and key:
                fields[key] += "\n" + line
            elif ":" in line:
                key, _, val = line.partition(":")
                fields[key] = val.strip()
        if "Package" in fields:
            fields["_base"] = base_url
            fields["_raw"] = stanza
            pkgs[fields["Package"]] = fields   # later sources override earlier ones
    return pkgs


def dep_names(field):
    """'a (>= 1) | b, c:any' -> [['a','b'], ['c']]"""
    groups = []
    for group in (field or "").split(","):
        alts = []
        for alt in group.split("|"):
            name = re.sub(r"\(.*?\)|\[.*?\]|<.*?>", "", alt).strip().split(":")[0]
            if name:
                alts.append(name)
        if alts:
            groups.append(alts)
    return groups


def resolve(wanted, pkgs):
    provides = {}
    for p in pkgs.values():
        for groups in dep_names(p.get("Provides")):
            for v in groups:
                provides.setdefault(v, []).append(p["Package"])
    base = {n for n, p in pkgs.items() if p.get("Essential") == "yes" or p.get("Priority") == "required"}
    chosen, missing, queue = {}, [], list(wanted)
    while queue:
        name = queue.pop()
        if name in chosen or name in base:
            continue
        p = pkgs.get(name) or (pkgs.get(provides[name][0]) if name in provides else None)
        if not p:
            missing.append(name)
            continue
        if p["Package"] in chosen or p["Package"] in base:
            continue
        chosen[p["Package"]] = p
        for field in ("Pre-Depends", "Depends"):
            for alts in dep_names(p.get(field)):
                if any(a in chosen or a in base for a in alts):
                    continue
                pick = next((a for a in alts if a in pkgs or a in provides), alts[0])
                queue.append(pick)
    return chosen, sorted(set(missing))


def build_apt_repo(sources, arch, wanted, repo, howto):
    """Downloads `wanted` packages plus everything they depend on (beyond a base system) into a
    self-contained apt repository at `repo` (pool/ + Packages). sources: [(base_url, suite, [components], compression)],
    later sources override earlier ones (so -updates wins)."""
    pkgs = {}
    for base, suite, comps, compression in sources:
        decompress = {"xz": lzma.decompress, "gz": gzip.decompress}[compression]
        for comp in comps:
            url = f"{base}/dists/{suite}/{comp}/binary-{arch}/Packages.{compression}"
            say(f"  · package list: {url}")
            data = url_bytes(url)
            if not data:
                return [f"couldn't download {url}"]
            pkgs.update(parse_packages(decompress(data).decode("utf-8", "replace"), base))
    chosen, missing = resolve(wanted, pkgs)
    pool = os.path.join(repo, "pool")
    os.makedirs(pool, exist_ok=True)
    say(f"  · {len(chosen)} packages to fetch (requested {len(wanted)}, plus dependencies)")
    errs = [f"not found: {m}" for m in missing[:10]]
    keep, stanzas = set(), []
    for i, (name, p) in enumerate(sorted(chosen.items()), 1):
        fn = os.path.basename(p["Filename"])
        dest = os.path.join(pool, fn)
        keep.add(fn)
        ok = os.path.exists(dest) and os.path.getsize(dest) == int(p.get("Size", -1))
        if not ok:
            if i % 25 == 0 or i == len(chosen):
                say(f"    {i}/{len(chosen)}")
            if not fetch_url(p["_base"] + "/" + p["Filename"], dest, resume=False):
                errs.append(f"download failed: {name}")
                continue
            h = hashlib.sha256(open(dest, "rb").read()).hexdigest()
            if p.get("SHA256") and h != p["SHA256"]:
                os.remove(dest)
                errs.append(f"checksum mismatch: {name}")
                continue
        stanzas.append(re.sub(r"(?m)^Filename: .*$", f"Filename: pool/{fn}", p["_raw"]))
    for old in os.listdir(pool):
        if old not in keep:
            os.remove(os.path.join(pool, old))
    text = "\n\n".join(stanzas) + "\n"
    with open(os.path.join(repo, "Packages"), "w") as f:
        f.write(text)
    with gzip.open(os.path.join(repo, "Packages.gz"), "wt") as f:
        f.write(text)
    with open(os.path.join(repo, "HOW-TO-USE.txt"), "w") as f:
        f.write(howto)
    return errs


def pi_apt_sources(suite):
    return [("http://deb.debian.org/debian", suite, ["main"], "xz"),
            ("http://archive.raspberrypi.com/debian", suite, ["main"], "gz")]


def fetch_pi_apt(item, rec):
    suite = item["params"].get("suite", "trixie")
    repo = os.path.join(PI, "apt", suite)
    errs = build_apt_repo(pi_apt_sources(suite), "arm64", item["params"]["packages"], repo,
                          f"On this computer: control panel > Software > 'Share with my network' (or bash software/serve.sh).\n"
                          f"On the Raspberry Pi (Raspberry Pi OS based on Debian {suite}):\n"
                          f"  echo 'deb [trusted=yes] http://YOUR-COMPUTER-NAME.local:8091/pi/apt/{suite} ./' | sudo tee /etc/apt/sources.list.d/localllm.list\n"
                          f"  sudo apt update && sudo apt install <package>\n")
    rec["bytes"] = du(repo)
    return errs


def remove_pi_apt(item, rec):
    shutil.rmtree(os.path.join(PI, "apt"), ignore_errors=True)


# ------------------------------------------------------------------ Arduino
def write_arduino_cfg(urls):
    os.makedirs(ARD, exist_ok=True)
    lines = ["board_manager:", "  additional_urls:"] + [f"    - {u}" for u in urls] + [
        "directories:", f"  data: {os.path.join(ARD, 'data')}", f"  downloads: {os.path.join(ARD, 'downloads')}",
        f"  user: {os.path.join(ARD, 'sketchbook')}", "updater:", "  enable_notification: false", ""]
    with open(ARD_CFG, "w") as f:
        f.write("\n".join(lines))


def ard(*args, quiet=True):
    return run(["arduino-cli", "--config-file", ARD_CFG, *args], ENV, quiet=quiet)


def ensure_arduino_cli():
    """Uses an installed arduino-cli, or keeps a private copy in software/tools (installs nothing)."""
    if have("arduino-cli"):
        return True
    osname = "macOS_ARM64" if IS_MAC else "Linux_64bit"
    asset = github_asset("arduino/arduino-cli", rf"^arduino-cli_[\d.]+_{osname}\.tar\.gz$")
    if not asset:
        return False
    say(f"  · private copy of {asset['name']} (software/tools)")
    tmp = tempfile.mkdtemp()
    tb = os.path.join(tmp, asset["name"])
    if not fetch_url(asset["browser_download_url"], tb, resume=False):
        return False
    os.makedirs(os.path.join(TOOLS, "bin"), exist_ok=True)
    run(["tar", "-xzf", tb, "-C", os.path.join(TOOLS, "bin"), "arduino-cli"], ENV, quiet=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return have("arduino-cli")


def fetch_arduino_cores(item, rec):
    if not ensure_arduino_cli():
        return ["couldn't get arduino-cli (online needed for the first download)"]
    write_arduino_cfg(item["params"]["urls"])
    errs = []
    say("  · board lists")
    if ard("core", "update-index") != 0:
        errs.append("some board lists couldn't be downloaded")
    for core in item["params"]["cores"]:
        say(f"  · {core}")
        if ard("core", "install", core) != 0:
            errs.append(core)
        else:
            ard("core", "upgrade", core)
    rec["bytes"] = du(os.path.join(ARD, "data")) + du(os.path.join(ARD, "downloads"))
    return errs


def remove_arduino_cores(item, rec):
    for core in item["params"]["cores"]:
        ard("core", "uninstall", core)
    shutil.rmtree(os.path.join(ARD, "downloads", "packages"), ignore_errors=True)


def fetch_arduino_libs(item, rec):
    if not ensure_arduino_cli():
        return ["couldn't get arduino-cli (online needed for the first download)"]
    if not os.path.exists(ARD_CFG):
        write_arduino_cfg([])
    ard("lib", "update-index")
    errs = []
    for lib in item["params"]["libraries"]:
        say(f"  · {lib}")
        if ard("lib", "install", lib) != 0:
            errs.append(lib)
    rec["bytes"] = du(os.path.join(ARD, "sketchbook", "libraries"))
    return errs


def remove_arduino_libs(item, rec):
    for lib in item["params"]["libraries"]:
        ard("lib", "uninstall", lib)


def install_arduino_ide_config(item):
    """Points Arduino IDE 2 at these offline cores and libraries (keeps a backup of its old settings)."""
    cfg = os.path.join(HOME, ".arduinoIDE", "arduino-cli.yaml")
    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    if os.path.exists(cfg) and not os.path.exists(cfg + ".before-localllm"):
        shutil.copy2(cfg, cfg + ".before-localllm")
    shutil.copy2(ARD_CFG, cfg)
    say(f"  ✓ Arduino IDE will use the offline cores and libraries (old settings saved as {cfg}.before-localllm)")
    return 0


# ------------------------------------------------------------------ VS Code
def marketplace_urls(ns, name, target):
    base = f"https://marketplace.visualstudio.com/_apis/public/gallery/publishers/{ns}/vsextensions/{name}/latest/vspackage"
    return (f"{base}?targetPlatform={target}", base)


def fetch_vsix(urls, dest, ns, name):
    expected = (ns.casefold(), name.casefold())

    def matches(publisher, extension):
        return (isinstance(publisher, str) and isinstance(extension, str)
                and (publisher.casefold(), extension.casefold()) == expected)

    with tempfile.TemporaryDirectory(dir=os.path.dirname(dest)) as directory:
        tmp = os.path.join(directory, "extension.vsix")
        for url in urls:
            if subprocess.run(["curl", "-q", "-fsL", "--compressed", "-A", UA, "-o", tmp, url]).returncode:
                continue
            try:
                with zipfile.ZipFile(tmp) as archive:
                    manifest = ET.fromstring(archive.read("extension.vsixmanifest"))
                    schema = "{http://schemas.microsoft.com/developer/vsx-schema/2011}"
                    if manifest.tag != schema + "PackageManifest":
                        continue
                    identity = manifest.find(f"{schema}Metadata/{schema}Identity")
                    if identity is None or not matches(identity.get("Publisher"), identity.get("Id")):
                        continue
                    package = json.loads(archive.read("extension/package.json"))
                    if not isinstance(package, dict) or not matches(package.get("publisher"), package.get("name")):
                        continue
                    if archive.testzip() is not None:
                        continue
            except (OSError, LookupError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile, zlib.error):
                continue
            os.replace(tmp, dest)
            return True
    return False


def fetch_vscode(item, rec):
    if IS_LINUX:
        errs = fetch_linux(item, rec)
        target, vsx = "linux-x64", os.path.join(VSX, "linux-x64")
    else:
        errs = fetch_brew(item, rec) if have("brew") else ["Homebrew isn't installed"]
        target, vsx = "darwin-arm64", VSX
    os.makedirs(vsx, exist_ok=True)
    for ext in item["params"]["extensions"]:
        ns, name = ext.split(".", 1)
        dest = os.path.join(vsx, f"{ext}.vsix")
        say(f"  · extension {ext}")
        url = None
        for path in (f"{ns}/{name}/{target}/latest", f"{ns}/{name}/latest"):
            meta = url_text(f"https://open-vsx.org/api/{path}")
            try:
                url = json.loads(meta)["files"]["download"] if meta else None
            except Exception:
                url = None
            if url:
                break
        urls = (url,) if url else marketplace_urls(ns, name, target)
        if not fetch_vsix(urls, dest, ns, name):
            errs.append(ext)
    rec["bytes"] = rec.get("bytes", 0) + du(VSX)
    return errs


def remove_vscode(item, rec):
    if IS_LINUX:
        remove_linux(item, rec)
        shutil.rmtree(os.path.join(VSX, "linux-x64"), ignore_errors=True)
        return
    remove_brew(item, rec)
    for f in glob.glob(os.path.join(VSX, "*.vsix")):
        os.remove(f)


def install_vscode(item):
    if IS_LINUX:
        rc = install_linux(item)
        code, vsx = (which("code") or "/usr/bin/code"), os.path.join(VSX, "linux-x64")
    else:
        rc = install_brew(item)
        code, vsx = "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code", VSX
    if not os.path.exists(code):
        say("  !! VS Code isn't installed")
        return 1
    for vsix in sorted(glob.glob(os.path.join(vsx, "*.vsix"))):
        say(f"  · {os.path.basename(vsix)}")
        rc |= run([code, "--install-extension", vsix, "--force"], ENV, quiet=True)
    return rc


# ------------------------------------------------------------------ dispatch

# ------------------------------------------------------------------ source mirrors (git) + release files
def fetch_git(item, rec):
    pr, errs = item["params"], []
    base = os.path.join(SW, pr["dest"])
    os.makedirs(base, exist_ok=True)
    for name, url in pr.get("repos", {}).items():
        say(f"  · {name}")
        if not git_sync(url, os.path.join(base, name)):
            errs.append(f"{name} download failed")
    for name, url in pr.get("files", {}).items():
        say(f"  · {name}")
        tmp = os.path.join(base, name + ".new")
        if fetch_url(url, tmp, resume=False):
            os.replace(tmp, os.path.join(base, name))
        else:
            errs.append(f"{name} download failed")
    rec["bytes"] = du(base)
    return errs


def remove_git(item, rec):
    shutil.rmtree(os.path.join(SW, item["params"]["dest"]), ignore_errors=True)


# ------------------------------------------------------------------ Bambu network plugin (needed for LAN printing)
def slicer_plugin_dirs():
    if sys.platform == "darwin":
        root = os.path.join(HOME, "Library", "Application Support")
    elif sys.platform == "win32":
        root = os.environ.get("APPDATA", os.path.join(HOME, "AppData", "Roaming"))
    else:
        root = os.path.join(HOME, ".config")
    return {app: os.path.join(root, app, "plugins") for app in ("BambuStudio", "OrcaSlicer")}


PLUGIN_STORE = os.path.join(SW, "3dprint", "slicer-plugins")


def fetch_slicer_plugins(item, rec):
    """Copies the plugin that Bambu Studio / OrcaSlicer downloaded, so it can be restored offline."""
    got = []
    for app, src in slicer_plugin_dirs().items():
        if os.path.isdir(src) and os.listdir(src):
            dest = os.path.join(PLUGIN_STORE, sys.platform, app)
            shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(src, dest, symlinks=True)
            got.append(app)
            say(f"  ✓ saved the {app} network plugin")
    rec["bytes"] = du(PLUGIN_STORE)
    if not got:
        return ["no plugin found yet: open Bambu Studio (or OrcaSlicer) once while online, connect to your printer, "
                "then click Refresh here"]
    return []


def remove_slicer_plugins(item, rec):
    shutil.rmtree(PLUGIN_STORE, ignore_errors=True)


def install_slicer_plugins(item):
    rc = 0
    for app, dest in slicer_plugin_dirs().items():
        src = os.path.join(PLUGIN_STORE, sys.platform, app)
        if not os.path.isdir(src):
            continue
        if os.path.isdir(dest) and os.listdir(dest):
            say(f"  ✓ {app} already has its plugin")
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True)
        say(f"  ✓ restored the {app} network plugin (restart {app})")
    return rc


# ------------------------------------------------------------------ Linux PCs (Ubuntu): apt repo + app downloads
UBUNTU_SUITES = {"24.04": "noble", "26.04": "resolute"}
UBUNTU_ARCH = "amd64"
TARGET_ENV = "LOCALLLM_UBUNTU_TARGET"
UBUNTU_KEYRING = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
_ubuntu_archive = None


def ubuntu_release(release=None):
    if release is None:
        release = os.environ.get(TARGET_ENV, "24.04")
    if release not in UBUNTU_SUITES:
        raise ValueError(f"unsupported Ubuntu target; set {TARGET_ENV} to 24.04 or 26.04")
    return release


def destination_release(info, arch, requested):
    fields = {}
    for line in info.splitlines():
        key, _, value = line.partition("=")
        fields[key] = value.strip().strip("\"'")
    if fields.get("ID") != "ubuntu" or arch != UBUNTU_ARCH:
        raise ValueError("unsupported destination: requires Ubuntu amd64")
    release = ubuntu_release(fields.get("VERSION_ID", ""))
    if requested is not None and requested != release:
        raise ValueError(f"{TARGET_ENV} must match destination Ubuntu {release}")
    return release


def ubuntu_repo(item, release):
    return Path(UBUNTU) / f"{release}-{UBUNTU_ARCH}" / item["id"]


def validate_repo(repo, release):
    marker = Path(repo) / "target"
    if not marker.is_file() or marker.read_bytes() != f"{release}-{UBUNTU_ARCH}\n".encode():
        raise ValueError(f"missing or mismatched Ubuntu repository: {repo}; fetch again")


class UbuntuArchive:
    """One private APT snapshot and content cache per fetch process."""

    def __init__(self, local_source=None, release=None):
        self.release = ubuntu_release(release)
        self.temp = tempfile.TemporaryDirectory(prefix="ubuntu-apt-")
        self.root = Path(self.temp.name).resolve()
        self.local = Path(local_source).resolve() if local_source is not None else None
        self.updated = False
        self.env = dict(os.environ, APT_CONFIG=str(self.root / "apt.conf"), LC_ALL="C")
        if "http_proxy" in self.env:
            self.env.setdefault("https_proxy", self.env["http_proxy"])
        for directory in ("etc/apt.conf.d", "etc/sources.list.d", "etc/preferences.d",
                          "etc/trusted.gpg.d", "state/lists/partial", "cache/archives/partial", "log"):
            (self.root / directory).mkdir(parents=True)
        (self.root / "state/status").touch()
        (self.root / "apt.conf").write_text(f"""
Dir::Etc "{self.root}/etc/";
Dir::Etc::main "-";
Dir::State "{self.root}/state/";
Dir::State::status "{self.root}/state/status";
Dir::Cache "{self.root}/cache/";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
Dir::Log "{self.root}/log/";
APT::Architecture "{UBUNTU_ARCH}";
APT::Architectures {{ "{UBUNTU_ARCH}"; }};
Acquire::Languages "none";
Acquire::https::AllowRedirect "false";
APT::Update::Error-Mode "any";
""")
        if self.local:
            sources = f"deb [trusted=yes] {self.local.as_uri()} ./\n"
        else:
            sources = "".join(
                f"deb [arch={UBUNTU_ARCH} signed-by={UBUNTU_KEYRING}] https://{host}.ubuntu.com/ubuntu "
                f"{UBUNTU_SUITES[self.release]}{suffix} main universe\n"
                for host, suffix in (("archive", ""), ("archive", "-updates"), ("security", "-security")))
        (self.root / "etc/sources.list").write_text(sources)

    def close(self):
        self.temp.cleanup()

    def apt(self, *args):
        result = subprocess.run(["apt-get", *args], env=self.env, cwd=self.root,
                                capture_output=True, text=True)
        if result.returncode:
            # APT diagnostics may include proxy credentials.
            action = "update" if args == ("update",) else "solve"
            raise ValueError(f"apt-get {action} failed ({result.returncode})")
        return result.stdout

    @staticmethod
    def download_command(uri, partial):
        return ["curl", "-q", "--proto", "=https", "-fs", "--retry", "3",
                "--connect-timeout", "30", "--max-time", "900", "-o", partial, uri]

    def artifact(self, uri, size, digest):
        url = urlsplit(uri)
        name = Path(unquote(url.path)).name
        if not re.fullmatch(r"[a-zA-Z0-9.+_~:-]+\.deb", name):
            raise ValueError("invalid APT filename")
        cached = self.root / digest
        if not cached.exists():
            if self.local:
                source = Path(unquote(url.path)).resolve()
                if url.scheme != "file" or self.local not in source.parents:
                    raise ValueError("invalid local package path")
                shutil.copyfile(source, cached)
            else:
                if url.scheme != "https" or url.netloc not in ("archive.ubuntu.com", "security.ubuntu.com"):
                    raise ValueError("unexpected Ubuntu package origin")
                partial = cached.with_suffix(".part")
                subprocess.run(self.download_command(uri, partial), env=self.env, check=True)
                partial.replace(cached)
        checksum = hashlib.sha256()
        with cached.open("rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                checksum.update(block)
        if cached.stat().st_size != size or checksum.hexdigest() != digest:
            cached.unlink()
            raise ValueError(f"checksum mismatch: {name}")
        return cached, name

    def build(self, wanted, repo, howto):
        repo = Path(repo)
        try:
            if not wanted or not all(re.fullmatch(r"[a-z0-9][a-z0-9.+-]*", n) for n in wanted):
                raise ValueError("invalid Ubuntu package request")
            if not self.updated:
                self.apt("update")
                self.updated = True
            # Installed Essential packages can pin shared dependencies to older versions.
            # Include matching upgrades in the archive, not in the install request.
            plan = self.apt("-qq", "--print-uris", "--download-only", "--no-install-recommends",
                            "-o", "Acquire::ForceHash=SHA256", "install", *wanted, "?essential")
            repo.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
                stage = Path(tmp) / "repo"
                (stage / "pool").mkdir(parents=True)
                stanzas = []
                selected = set()
                lines = plan.splitlines()
                for i, line in enumerate(lines, 1):
                    match = re.fullmatch(r"'([^']+)' \S+ (\d+) SHA256:([0-9a-f]{64})", line)
                    if not match:
                        raise ValueError("missing SHA256 in APT plan")
                    uri, size, digest = match.groups()
                    cached, name = self.artifact(uri, int(size), digest)
                    dest = stage / "pool" / name
                    shutil.copyfile(cached, dest)
                    control = subprocess.check_output(["dpkg-deb", "-f", dest], text=True,
                                                      stderr=subprocess.PIPE)
                    fields = Parser().parsestr(control)
                    selected.add(fields["Package"])
                    for group in dep_names(fields.get("Provides")):
                        selected.update(group)
                    stanzas.append(f"{control.rstrip()}\nFilename: pool/{name}\nSize: {size}\nSHA256: {digest}\n\n")
                    if i % 25 == 0 or (i == len(lines) and i > 25):
                        say(f"    {i}/{len(lines)}")
                # apt-get can interpret missing names as regexes or removal requests.
                missing = set(wanted) - selected
                if missing:
                    raise ValueError("not selected by APT: " + ", ".join(sorted(missing)))
                index = "".join(stanzas).encode()
                (stage / "Packages").write_bytes(index)
                (stage / "Packages.gz").write_bytes(gzip.compress(index))
                (stage / "HOW-TO-USE.txt").write_text(howto)
                (stage / "target").write_text(f"{self.release}-{UBUNTU_ARCH}\n")
                publish_directory(stage, repo)
            return []
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            return [f"Ubuntu APT ({', '.join(wanted)}): {exc}"]


def publish_directory(stage, repo):
    if not repo.exists():
        stage.rename(repo)
    else:
        # Staging cleanup must never own the only usable bundle.
        backup = Path(tempfile.mkdtemp(dir=repo.parent, prefix=f".{repo.name}-backup-"))
        previous = backup / "previous"
        try:
            repo.rename(previous)
            stage.rename(repo)
        except BaseException as failure:
            try:
                if previous.exists():
                    previous.rename(repo)
                backup.rmdir()
            except OSError as rollback:
                say(f"Directory rollback failed; check {backup}: {rollback}")
                raise failure from rollback
            raise
        shutil.rmtree(backup)


def _linux(item):
    return item.get("linux")


def ubuntu_spec(item, release):
    spec = _linux(item)
    return dict(spec, apt=spec.get("apt_by_release", {}).get(release, spec["apt"]))


def ubuntu_label(spec, release):
    unavailable = "".join(f"; {name} unavailable" for name in spec.get("unavailable", []))
    return f"Ubuntu {release} {UBUNTU_ARCH}{unavailable}"


def fetch_linux(item, rec):
    spec, errs = _linux(item), []
    if spec.get("apt"):
        release = ubuntu_release()
        spec = ubuntu_spec(item, release)
        repo = ubuntu_repo(item, release)
        global _ubuntu_archive
        if _ubuntu_archive is None or _ubuntu_archive.release != release:
            _ubuntu_archive = UbuntuArchive(release=release)
            atexit.register(_ubuntu_archive.close)
        howto = (f"{ubuntu_label(spec, release)}. Set {TARGET_ENV}={release} for the panel.\n"
                 f"Install with the control panel (Software > {item['title']} > Install), or:\n"
                 f"  python3 software/manage.py install {item['id']}\n")
        errs += _ubuntu_archive.build(spec["apt"], repo, howto)
    appdir = Path(APPS) / item["id"]
    if not errs and (spec.get("github") or spec.get("files")):
        appdir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=appdir.parent) as tmp:
            stage = Path(tmp) / "apps"
            stage.mkdir()
            errs = fetch_linux_apps(spec, appdir, stage)
            if not errs:
                publish_directory(stage, appdir)
    rec["bytes"] = du(appdir) + (du(repo) if spec.get("apt") else 0)
    return errs


def fetch_linux_apps(spec, appdir, stage):
    errs = []
    for g in spec.get("github", []):
        a = github_asset(g["repo"], g["match"])
        if not a:
            errs.append(f"{g['repo']}: no matching download in the latest release")
            continue
        dest = os.path.join(appdir, a["name"])
        if os.path.exists(dest) and os.path.getsize(dest) == a.get("size", -1):
            shutil.copy2(dest, stage)
            say(f"  ✓ already have {a['name']}")
            continue
        say(f"  · {a['name']}")
        if not fetch_url(a["browser_download_url"], os.path.join(stage, a["name"])):
            errs.append(f"download failed: {a['name']}")
    for name, url in spec.get("files", {}).items():
        say(f"  · {name}")
        if not fetch_url(url, os.path.join(stage, name), resume=False):
            errs.append(f"download failed: {name}")
    return errs


def remove_linux(item, rec):
    if _linux(item).get("apt"):
        release = ubuntu_release()
        shutil.rmtree(ubuntu_repo(item, release), ignore_errors=True)
        # A partial fetch can have apps and a manifest entry but no APT repo.
        manifest = load_manifest()
        for other in UBUNTU_SUITES:
            if other != release and (ubuntu_repo(item, other).exists() or rec_key(item, other) in manifest):
                return
    shutil.rmtree(os.path.join(APPS, item["id"]), ignore_errors=True)


def install_apt_repo(repo, packages):
    """apt-get install from one of our offline repositories (no internet needed)."""
    lst = tempfile.NamedTemporaryFile("w", suffix=".list", delete=False)
    lst.write(f"deb [trusted=yes] file:{repo} ./\n")
    lst.close()
    opts = ["-o", f"Dir::Etc::SourceList={lst.name}", "-o", "Dir::Etc::SourceParts=-", "-o", "APT::Get::List-Cleanup=0",
            "-o", "APT::Sandbox::User=root"]   # apt's download user can't read inside a home folder
    rc = sudo(["apt-get", *opts, "-o", "Acquire::Languages=none", "update", "-q"])
    if not rc:
        rc = sudo(["apt-get", *opts, "install", "-y", "-q", *packages])
    os.remove(lst.name)
    return rc


def validated_install_repo(item):
    requested = os.environ.get(TARGET_ENV)
    if requested is not None:
        ubuntu_release(requested)
    release = destination_release(Path("/etc/os-release").read_text(),
                                  subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip(),
                                  requested)
    repo = ubuntu_repo(item, release)
    validate_repo(repo, release)
    return release, repo


def install_linux(item):
    spec, rc = _linux(item), 0
    if spec.get("apt"):
        try:
            release, repo = validated_install_repo(item)
            spec = ubuntu_spec(item, release)
            say(ubuntu_label(spec, release))
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            say(f"!! Cannot install Ubuntu packages: {exc}")
            return 1
        rc |= install_apt_repo(repo, spec["apt"])
    appdir = os.path.join(APPS, item["id"])
    apps_home = os.path.join(HOME, "Applications")
    for f in sorted(os.listdir(appdir)) if os.path.isdir(appdir) else []:
        path = os.path.join(appdir, f)
        if f.endswith(".deb"):
            say(f"  · {f}")
            rc |= sudo(["apt-get", "install", "-y", "-q", path])
        elif f.lower().endswith(".appimage"):
            os.makedirs(apps_home, exist_ok=True)
            dest = os.path.join(apps_home, f)
            shutil.copy2(path, dest)
            os.chmod(dest, 0o755)
            name = re.split(r"[-_]\d|_Linux|_ubuntu|-linux", f, maxsplit=1)[0].replace("_", " ")
            desk = os.path.join(HOME, ".local", "share", "applications", f"localllm-{item['id']}-{len(name)}.desktop")
            os.makedirs(os.path.dirname(desk), exist_ok=True)
            with open(desk, "w") as fh:
                fh.write(f"[Desktop Entry]\nType=Application\nName={name}\nExec=\"{dest}\" %F\nTerminal=false\nCategories=Graphics;Engineering;\n")
            say(f"  ✓ {name} → ~/Applications (in your app menu)")
        elif f.endswith((".tar.gz", ".tar.xz", ".zip")):
            say(f"  · {f} is in software/apps/{item['id']}/ (unpack it where you want it)")
    return rc

KINDS = {
    "brew": (fetch_brew, remove_brew, install_brew),
    "uv-python": (fetch_uv_python, remove_uv_python, None),
    "wheels": (fetch_wheels, remove_wheels, None),
    "node": (fetch_node, remove_node, install_node),
    "npm": (fetch_npm, remove_npm, None),
    "web-static": (fetch_web_static, remove_web_static, None),
    "url": (fetch_url_item, remove_url_item, None),
    "pico": (fetch_pico, remove_pico, None),
    "pi-apt": (fetch_pi_apt, remove_pi_apt, None),
    "arduino-cores": (fetch_arduino_cores, remove_arduino_cores, install_arduino_ide_config),
    "arduino-libs": (fetch_arduino_libs, remove_arduino_libs, None),
    "vscode": (fetch_vscode, remove_vscode, install_vscode),
    "git": (fetch_git, remove_git, None),
    "slicer-plugins": (fetch_slicer_plugins, remove_slicer_plugins, install_slicer_plugins),
}

MAC_ONLY = {"brew", "vscode"}


def handlers(item):
    """(fetch, remove, install, why-unavailable) for this computer."""
    if item["kind"] in MAC_ONLY and not IS_MAC:
        if IS_LINUX and _linux(item):
            if item["kind"] == "vscode":
                return fetch_vscode, remove_vscode, install_vscode, None
            return fetch_linux, remove_linux, install_linux, None
        return None, None, None, "Mac only for now"
    f, r, i = KINDS[item["kind"]]
    return f, r, i, None


def rec_key(item, release=None):
    """Manifest key: Linux downloads of Mac-style bundles are tracked separately (a copied folder may have both)."""
    if item["kind"] not in MAC_ONLY or not IS_LINUX:
        return item["id"]
    key = item["id"] + "@linux"
    if _linux(item) and _linux(item).get("apt"):
        key += f"-{ubuntu_release(release)}-{UBUNTU_ARCH}"
    return key


USAGE = {
    "brew": "Install from the offline copy: Install button, or `source software/offline-env.sh` then `brew install NAME`.",
    "uv-python": "`source software/offline-env.sh` then `uv venv --python 3.12` (uses the offline Pythons).",
    "wheels": "`source software/offline-env.sh` then `pip install NAME` (or `uv pip install NAME`) inside a virtual environment.",
    "node": "Install button for this Mac. Pi: copy software/node/node-*-linux-arm64.tar.xz to the Pi and untar into /usr/local.",
    "npm": "`source software/offline-env.sh` then `npm install NAME` in your project.",
    "web-static": "Plain files in software/web/ (see index.html there); copy them next to your page.",
    "url": "Raspberry Pi Imager > Choose OS > Use custom, then pick the file in software/pi/images/.",
    "pico": "Pico SDK in software/pi/pico/pico-sdk (export PICO_SDK_PATH there); MicroPython .uf2 files in software/pi/pico/micropython.",
    "pi-apt": "Share with my network, then on the Pi follow software/pi/apt/*/HOW-TO-USE.txt.",
    "arduino-cores": "`source software/offline-env.sh` then use arduino-cli; Install button points Arduino IDE at these cores.",
    "arduino-libs": "Installed into software/arduino/sketchbook/libraries (arduino-cli and Arduino IDE after Install on cores).",
    "vscode": "Install button installs VS Code and all the extensions offline.",
    "git": "Source copies in software/3dprint/klipper (git repos + web interface zips); copy to the printer's Pi to install or repair.",
    "slicer-plugins": "Install button puts the saved plugin back on a new or reset computer, so Bambu Studio / OrcaSlicer can print over LAN offline.",
}


def status():
    cat, man = load_catalog(), load_manifest()
    items = []
    for it in cat["items"]:
        rec = man.get(rec_key(it), {})
        f, _, inst, why = handlers(it)
        usage = USAGE.get(it["kind"], "")
        if not IS_MAC and it["kind"] in MAC_ONLY and not why:
            usage = "Install button installs it from the offline copy (apt packages and apps)."
        if IS_LINUX and _linux(it) and _linux(it).get("apt"):
            release = ubuntu_release()
            spec = ubuntu_spec(it, release)
            it = dict(it, linux=spec, desc=f"{ubuntu_label(spec, release)}. {it['desc']}")
        items.append(dict(it, fetched_at=rec.get("fetched_at"), ok=rec.get("ok"), bytes=rec.get("bytes", 0),
                          errors=rec.get("errors", []), installable=inst is not None,
                          available=why is None, unavailable_reason=why, usage=usage))
    d = shutil.disk_usage(HERE)
    return {"categories": cat["categories"], "items": items, "total_bytes": sum(i["bytes"] for i in items), "disk_free": d.free}


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd, ids = sys.argv[1], sys.argv[2:]
    if cmd == "status":
        try:
            print(json.dumps(status()))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if cmd in ("fetch", "remove") and ids == ["all"]:
        ids = [i["id"] for i in load_catalog()["items"]]
    items = [item_by_id(i) for i in ids]
    # Validate the whole selection before changing downloads or running any installer.
    if cmd == "install":
        try:
            for item in items:
                if IS_LINUX and (_linux(item) or {}).get("apt"):
                    validated_install_repo(item)
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            say(f"!! Cannot install Ubuntu packages: {exc}")
            return 1
    else:
        try:
            keys = {item["id"]: rec_key(item) for item in items}
        except ValueError as exc:
            say(f"!! {exc}")
            return 1
    failed = 0
    for item in items:
        fetch, remove, install, why = handlers(item)
        if why:
            say(f"== {item['title']}: {why}; skipped")
            continue
        if cmd != "install":
            key = keys[item["id"]]
            if IS_LINUX and _linux(item) and _linux(item).get("apt"):
                say(ubuntu_label(_linux(item), ubuntu_release()))
            rec = load_manifest().get(key, {})
        if cmd == "fetch":
            if not online():
                say("!! No internet connection: downloads need to be done online.")
                return 1
            say(f"== {item['title']}")
            t = time.time()
            try:
                errs = fetch(item, rec)
            except Exception as e:  # keep going with the other bundles
                errs = [f"error: {e}"]
            rec.update(fetched_at=time.time(), ok=not errs, errors=errs)
            man = load_manifest()
            man[key] = rec
            save_manifest(man)
            mins = (time.time() - t) / 60
            if errs:
                failed += 1
                say(f"  !! finished with problems ({mins:.0f} min): " + "; ".join(errs[:8]))
            else:
                say(f"  ✓ done ({rec.get('bytes', 0) / 2**30:.2f} GB, {mins:.0f} min)")
        elif cmd == "remove":
            say(f"== removing {item['title']}")
            remove(item, rec)
            man = load_manifest()
            man.pop(key, None)
            save_manifest(man)
            say("  ✓ removed")
        elif cmd == "install":
            if not install:
                say(f"{item['title']}: {USAGE.get(item['kind'], '')}")
                continue
            say(f"== installing {item['title']} from the offline copy")
            rc = install(item)
            say("  ✓ installed" if rc == 0 else "  !! install had problems (see above)")
            failed += rc != 0
        else:
            print(__doc__)
            return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
