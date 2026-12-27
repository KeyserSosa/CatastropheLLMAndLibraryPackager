"""The platform interface. Each OS implements these; shared code never checks the OS itself."""
import os

from .. import paths


class NotYet(SystemExit):
    pass


class Platform:
    name = "unknown"
    label = "this computer"

    def _todo(self, what):
        raise NotYet(f"{what} isn't supported on {self.label} yet (LocalLLM supports macOS today; "
                     f"Linux and Windows are coming).")

    # ---- tools and PATH
    def extra_paths(self):
        """Folders with our tools (package manager, uv, opencode) to put on PATH."""
        return [os.path.join(paths.HOME, ".local", "bin"), os.path.join(paths.HOME, ".opencode", "bin")]

    def install_prerequisites(self):
        """Package manager, Ollama, uv, kiwix-serve. Returns True if everything needed is there."""
        self._todo("Installing apps")

    def kiwix_serve(self):
        """Path to kiwix-serve, or None."""
        from ..util import which
        b = os.path.join(paths.BIN, "kiwix-serve" + (".exe" if os.name == "nt" else ""))
        return b if os.path.exists(b) else which("kiwix-serve")

    def install_opencode(self):
        self._todo("Installing OpenCode")

    def build_tray_app(self):
        """Menu bar / tray icon. Optional; return False if not available."""
        return False

    # ---- Ollama
    def ollama_installed(self):
        from ..util import which
        return bool(which("ollama"))

    def configure_ollama(self, settings):
        """Persist Ollama environment settings (dict) so the Ollama app/service uses them."""
        self._todo("Configuring Ollama")

    def start_ollama(self):
        self._todo("Starting Ollama")

    def restart_ollama(self):
        self.start_ollama()

    # ---- desktop integration
    def open_url(self, url):
        import webbrowser
        webbrowser.open(url)

    def open_path(self, path):
        self._todo("Opening folders")

    def notify(self, title, text):
        pass

    def choose_folder(self, prompt):
        """Shows the OS folder picker. Returns a path or None if cancelled."""
        self._todo("Choosing folders")

    def open_terminal(self, lines, title="LocalLLM"):
        """Opens a new terminal window running these shell lines."""
        self._todo("Opening a terminal")

    def keep_awake(self, pid):
        """Stops the computer sleeping while process `pid` runs (best effort)."""

    def local_hostname(self):
        import socket
        return socket.gethostname()

    def top_level_folders(self):
        """Folders too broad to hand to the AI (in addition to home and /)."""
        return ["Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music", "Videos"]

    def protected_folders(self):
        """Folders the AI may never get (and nothing inside them)."""
        return [os.path.join(paths.HOME, ".ssh")]

    # ---- monthly schedule
    def schedule_monthly(self):
        self._todo("Scheduling monthly updates")

    def unschedule_monthly(self):
        pass

    def monthly_scheduled(self):
        return False

    # ---- process lookup (for things started before pid files existed)
    def kill_matching(self, pattern, force=False):
        pass

    def any_matching(self, pattern):
        return False

    # ---- sandbox (AI terminal + coding agent)
    sandbox_name = None

    def make_sandbox_profile(self, mode, out, workdir, root=None):
        """Writes the sandbox rules for mode 'terminal' or 'agent'. Returns True on success."""
        self._todo("The AI sandbox")

    def sandboxed(self, profile, argv, env_vars):
        """argv that runs `argv` inside the sandbox with these environment variables."""
        self._todo("The AI sandbox")

    def sandbox_check(self, mode=None, root=None, capture_output=False):
        """Runs the sandbox self-test. Returns the number of failures (0 = all passed), streaming the
        output; with capture_output=True returns (failures, output text) instead."""
        self._todo("The AI sandbox")

    # ---- the chat's AI terminal (Open Terminal): how its start.sh launches it inside the sandbox
    terminal_profile_name = "sandbox.profile"

    def terminal_launch(self):
        """(sandboxed launcher text, [older sandboxed variants to upgrade])"""
        self._todo("The AI terminal sandbox")

    def lock_file(self, path):
        """Stops other programs rewriting the launcher behind our back (best effort)."""

    def unlock_file(self, path):
        pass

    # ---- cards (micro SD / USB) for the boot card
    def removable_disks(self):
        """[{'id', 'dev', 'raw', 'size' (bytes), 'name'}] for external/removable disks only."""
        self._todo("Writing cards")

    def unmount_disk(self, disk):
        self._todo("Writing cards")

    def reread_partitions(self, disk):
        pass

    def partition_device(self, disk, num):
        self._todo("Writing cards")

    def format_exfat(self, part, label):
        self._todo("Writing cards")

    def mount_partition(self, part, label):
        self._todo("Writing cards")

    def eject_disk(self, disk):
        pass

    def find_volume(self, label):
        """Mount point of a mounted volume with this label, or None."""
        return None

    def external_volumes(self):
        """Mounted volumes on external drives: [{'mount', 'label', 'fs', 'disk', 'size', 'free'}]."""
        return []

    def erase_exfat(self, disk, label):
        """Erases the whole disk as one exFAT volume; returns its mount point or None."""
        self._todo("Erasing drives")

