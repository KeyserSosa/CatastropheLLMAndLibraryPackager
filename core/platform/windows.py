"""Windows (NVIDIA GPU) — phase 3. Planned: winget installs, Task Scheduler, a notification-area
icon, PowerShell dialogs/toasts, and the AI terminal + coding agent inside WSL2 for containment."""
import os

from .base import Platform


class Windows(Platform):
    name = "windows"
    label = "Windows"

    def extra_paths(self):
        local = os.environ.get("LOCALAPPDATA", "")
        return [os.path.join(local, "Programs", "Ollama")] + super().extra_paths()

    def open_path(self, path):
        os.startfile(path)  # noqa: only on Windows
