"""macOS (Apple Silicon): Homebrew, the Ollama app, launchd, Terminal, and the Seatbelt sandbox."""
import os
import plistlib
import shutil
import re
import secrets
import subprocess
import tempfile
import time

from .. import paths
from ..util import capture, fetch_text, run, say, which
from .base import Platform

SYNC_LABEL = "com.localllm.sync"
SYNC_PLIST = os.path.join(paths.HOME, "Library", "LaunchAgents", SYNC_LABEL + ".plist")


def _osa_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


class MacOS(Platform):
    name = "macos"
    label = "macOS"
    sandbox_name = "macOS sandbox (Seatbelt)"

    def extra_paths(self):
        return ["/opt/homebrew/bin", "/usr/local/bin"] + super().extra_paths()

    # ------------------------------------------------------------------ installing
    def _brew(self):
        b = which("brew")
        if b:
            return b
        say("Homebrew not found. Installing it (it will ask for your Mac password)...")
        subprocess.call(["/bin/bash", "-c",
                         '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'])
        return which("brew")

    def install_prerequisites(self):
        brew = self._brew()
        if not brew:
            say("!! Homebrew isn't installed; it's needed for the rest.")
            return False
        if os.path.isdir("/Applications/Ollama.app"):
            say("Ollama app already installed; updating via brew if it was installed that way")
            capture([brew, "upgrade", "--cask", "ollama"])
        else:
            run([brew, "install", "--cask", "ollama"])
        run([brew, "install", "uv"])
        if not self.kiwix_serve():
            if run([brew, "install", "kiwix-tools"], quiet=True) != 0:
                self._kiwix_from_kiwix_org()
        return bool(which("ollama") or os.path.isdir("/Applications/Ollama.app")) and bool(which("uv"))

    def _kiwix_from_kiwix_org(self):
        say("kiwix-tools not in Homebrew; fetching Kiwix's macOS build...")
        rel = "https://download.kiwix.org/release/kiwix-tools"
        listing = fetch_text(rel + "/") or ""
        names = sorted(set(re.findall(r"kiwix-tools_macos-arm64-[0-9.]+\.tar\.gz", listing)),
                       key=lambda n: [int(x) for x in re.findall(r"\d+", n.split("arm64-")[1])])
        if not names:
            say("!! Couldn't get kiwix-serve. Fallback: install Kiwix from the Mac App Store and open the .zim files in library/.")
            return
        t = names[-1]
        tmp = tempfile.mkdtemp()
        if run(["curl", "-fL", "-o", os.path.join(tmp, t), f"{rel}/{t}"]) == 0:
            run(["tar", "-xzf", os.path.join(tmp, t), "-C", tmp], quiet=True)
            src = os.path.join(tmp, t[:-len(".tar.gz")])
            paths.ensure_dirs(paths.BIN)
            for f in os.listdir(src):
                if f.startswith("kiwix-"):
                    os.replace(os.path.join(src, f), os.path.join(paths.BIN, f))
            capture(["xattr", "-dr", "com.apple.quarantine", paths.BIN])
            say(f"kiwix-serve installed in {paths.BIN}")

    def install_opencode(self):
        if which("opencode"):
            return True
        brew = which("brew")
        if brew and (run([brew, "install", "opencode"], quiet=True) == 0 or
                     run([brew, "install", "sst/tap/opencode"], quiet=True) == 0):
            return bool(which("opencode"))
        run(["/bin/bash", "-c", "curl -fsSL https://opencode.ai/install | bash"])
        return bool(which("opencode"))

    def build_tray_app(self):
        return run(["bash", os.path.join(paths.ROOT, "menubar", "build.sh")]) == 0

    # ------------------------------------------------------------------ Ollama
    def ollama_installed(self):
        return os.path.isdir("/Applications/Ollama.app") or super().ollama_installed()

    def configure_ollama(self, settings):
        for k, v in settings.items():
            capture(["launchctl", "setenv", k, str(v)])
        zshrc = os.path.join(paths.HOME, ".zshrc")
        try:
            have = "OLLAMA_CONTEXT_LENGTH" in open(zshrc).read()
        except FileNotFoundError:
            have = False
        if not have:
            with open(zshrc, "a") as f:
                f.write("".join(f"export {k}={v}\n" for k, v in settings.items()))

    def start_ollama(self):
        capture(["open", "-a", "Ollama"])

    def restart_ollama(self):
        capture(["osascript", "-e", 'quit app "Ollama"'])
        time.sleep(2)
        self.start_ollama()

    # ------------------------------------------------------------------ desktop
    def open_url(self, url):
        capture(["open", url])

    def open_path(self, path):
        capture(["open", path])

    def notify(self, title, text):
        capture(["osascript", "-e",
                 f'display notification {_osa_str(text)} with title {_osa_str(title)} sound name "Glass"'])

    def choose_folder(self, prompt):
        rc, out = capture(["osascript", "-e", f"POSIX path of (choose folder with prompt {_osa_str(prompt)})"],
                          timeout=600)
        return out.strip().rstrip("/") or None if rc == 0 else None

    def open_terminal(self, lines, title="LocalLLM"):
        paths.ensure_dirs()
        cmd = os.path.join(paths.LOGS, f".term-{secrets.token_hex(3)}.command")
        with open(cmd, "w") as f:
            f.write("#!/bin/bash\nrm -f \"$0\"\n" + "\n".join(lines) + "\n")
        os.chmod(cmd, 0o700)
        capture(["open", "-a", "Terminal", cmd])

    def keep_awake(self, pid):
        try:
            subprocess.Popen(["caffeinate", "-i", "-w", str(pid)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            pass

    def local_hostname(self):
        rc, out = capture(["scutil", "--get", "LocalHostName"])
        return (out.strip() + ".local") if rc == 0 and out.strip() else super().local_hostname()

    def top_level_folders(self):
        return super().top_level_folders() + ["Library"]

    def protected_folders(self):
        return super().protected_folders() + [os.path.join(paths.HOME, "Library")]

    # ------------------------------------------------------------------ monthly schedule (launchd)
    def schedule_monthly(self):
        os.makedirs(os.path.dirname(SYNC_PLIST), exist_ok=True)
        sync = os.path.join(paths.ROOT, "sync.sh")
        with open(SYNC_PLIST, "w") as f:
            f.write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{SYNC_LABEL}</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>{sync}</string></array>
  <key>StartCalendarInterval</key><dict><key>Day</key><integer>1</integer><key>Hour</key><integer>3</integer><key>Minute</key><integer>17</integer></dict>
  <key>StandardErrorPath</key><string>{paths.LOGS}/sync-launchd.err</string>
</dict></plist>
""")
        capture(["launchctl", "unload", SYNC_PLIST])
        return capture(["launchctl", "load", SYNC_PLIST])[0] == 0

    def unschedule_monthly(self):
        if os.path.exists(SYNC_PLIST):
            capture(["launchctl", "unload", SYNC_PLIST])
            os.remove(SYNC_PLIST)

    def monthly_scheduled(self):
        return os.path.exists(SYNC_PLIST)

    # ------------------------------------------------------------------ processes
    def kill_matching(self, pattern, force=False):
        capture(["pkill"] + (["-9"] if force else []) + ["-f", pattern])

    def any_matching(self, pattern):
        return capture(["pgrep", "-f", pattern])[0] == 0

    # ------------------------------------------------------------------ sandbox (Seatbelt)
    def make_sandbox_profile(self, mode, out, workdir, root=None):
        argv = ["bash", os.path.join(paths.ROOT, "sandbox", "make-profile.sh"), mode, out, workdir] + ([root] if root else [])
        rc, msg = capture(argv)
        if rc != 0:
            say(msg.strip())
        return rc == 0

    def sandboxed(self, profile, argv, env_vars):
        return ["/usr/bin/sandbox-exec", "-f", profile, "/usr/bin/env"] + [f"{k}={v}" for k, v in env_vars.items()] + list(argv)

    def sandbox_check(self, mode=None, root=None, capture_output=False):
        argv = ["bash", os.path.join(paths.ROOT, "sandbox", "check-macos.sh")] + ([mode] if mode else []) + ([root] if root else [])
        return capture(argv) if capture_output else run(argv)

    terminal_profile_name = "sandbox.sb"

    def terminal_launch(self):
        # HOME is workspace/ so the chat's file browser opens there (with links to the allowed folders)
        return ('HOME="$PWD" nohup /usr/bin/sandbox-exec -f "$ROOT/sandbox.sb" "$ROOT/bin/open-terminal" run',
                ['nohup /usr/bin/sandbox-exec -f "$ROOT/sandbox.sb" "$ROOT/bin/open-terminal" run'])

    def lock_file(self, path):
        if os.path.exists(path):
            capture(["chflags", "uchg", path])

    def unlock_file(self, path):
        if os.path.exists(path):
            capture(["chflags", "nouchg", path])

    # ------------------------------------------------------------------ cards (diskutil)
    def _info(self, ident):
        rc, out = capture(["diskutil", "info", "-plist", ident])
        return plistlib.loads(out.encode()) if rc == 0 else {}

    def removable_disks(self):
        rc, out = capture(["diskutil", "list", "-plist", "external", "physical"])
        if rc != 0:
            return []
        disks = []
        for ident in plistlib.loads(out.encode()).get("WholeDisks", []):
            i = self._info(ident)
            if i.get("Internal") or i.get("VirtualOrPhysical") == "Virtual":
                continue
            if i.get("DeviceBlockSize", 512) != 512:
                continue
            disks.append({"id": ident, "dev": f"/dev/{ident}", "raw": f"/dev/r{ident}", "size": i.get("TotalSize", 0),
                          "name": i.get("MediaName") or i.get("IORegistryEntryName") or ident})
        return disks

    def unmount_disk(self, disk):
        capture(["diskutil", "unmountDisk", "force", disk["dev"]])

    def reread_partitions(self, disk):
        time.sleep(2)
        capture(["diskutil", "unmountDisk", "force", disk["dev"]])   # macOS re-reads the table here

    def partition_device(self, disk, num):
        return f"{disk['dev']}s{num}"

    def format_exfat(self, part, label):
        rc, out = capture(["newfs_exfat", "-v", label, part.replace("/dev/disk", "/dev/rdisk")], timeout=600)
        if rc != 0:
            say(out.strip())
        return rc == 0

    def mount_partition(self, part, label):
        capture(["diskutil", "mount", part])
        return self._info(part).get("MountPoint") or None

    def eject_disk(self, disk):
        capture(["diskutil", "eject", disk["dev"]])

    def find_volume(self, label):
        p = f"/Volumes/{label}"
        return p if os.path.ismount(p) else None

    def external_volumes(self):
        rc, out = capture(["diskutil", "list", "-plist"])
        if rc != 0:
            return []
        ids = []
        for d in plistlib.loads(out.encode()).get("AllDisksAndPartitions", []):
            ids += [p["DeviceIdentifier"] for p in d.get("Partitions", []) + d.get("APFSVolumes", []) if p.get("MountPoint")]
            if d.get("MountPoint"):
                ids.append(d["DeviceIdentifier"])
        vols = []
        for ident in ids:
            i = self._info(ident)
            mp = i.get("MountPoint", "")
            if not mp.startswith("/Volumes/") or i.get("Internal", True) or i.get("BusProtocol") == "Disk Image":
                continue
            if i.get("VirtualOrPhysical") == "Virtual" and i.get("FilesystemType") != "apfs":
                continue
            try:
                usage = shutil.disk_usage(mp)
            except OSError:
                continue
            vols.append({"mount": mp, "label": i.get("VolumeName") or os.path.basename(mp),
                         "fs": i.get("FilesystemType", ""), "disk": i.get("ParentWholeDisk", ""),
                         "size": usage.total, "free": usage.free, "name": i.get("MediaName", "")})
        return vols

    def erase_exfat(self, disk, label):
        rc = run(["diskutil", "eraseDisk", "ExFAT", label, "GPT", disk["dev"]])
        if rc != 0:
            return None
        mp = f"/Volumes/{label}"
        return mp if os.path.ismount(mp) else None

