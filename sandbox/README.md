# How the AI is contained

Two things let the AI run commands on this Mac: the chat's **AI terminal** (Open Terminal, under
Workspace in the chat) and the **coding agent** (`bash code.sh`). Both run inside a macOS sandbox
(Seatbelt, the same mechanism Cursor, Codex and Claude Code use).

Inside the sandbox the AI **can**: read and write `workspace/` (or the project you pass to code.sh)
and folders listed in `allowed-folders.txt`; use temp and developer caches (npm, cargo, go, gradle,
uv); read system and Homebrew files; the agent can reach Ollama on this Mac.

It **can't**: read the rest of your home folder (SSH keys, Documents, Desktop, browser data, other
projects), read the library or the chat's database, change these scripts, use the keychain, send
Apple Events to control other apps, or reach the internet (unless you set it in `sandbox.conf`).

Extra safeguards
- **Fail closed**: every `start.sh` re-runs `sandbox-check.sh`. If any check fails, the AI terminal
  is disabled instead of running unprotected.
- **Locked launcher**: the terminal's start script is locked (`chflags uchg`), so the chat can't
  rewrite it without the sandbox. Consequence: update Open Terminal by re-running `start.sh` while
  online, not from the chat's Machines page.
- **Ask first**: OpenCode asks before editing files or running commands (`opencode.json`).
- **Undo**: code.sh snapshots uncommitted git changes to `refs/ai-snapshots/…` before each session.
- The chat itself only listens on this Mac (127.0.0.1).

Limits (be aware)
- Inside its folder the AI can still delete or break things. Use git, and review before approving.
- Developer caches are writable, so a malicious package could tamper with them.
- With internet turned on in `sandbox.conf`, code the AI runs could send data out.

## Linux (Ubuntu)
On Linux the same rules are enforced with **bubblewrap** (`bwrap`, the sandbox Flatpak uses), set up
by `core/platform/linux_sandbox.py`:
- The AI sees the system read-only and an **empty** home folder; only its working folder, the folders
  you added, its own tool folders and developer caches are real. `LocalLLM/software` is read-only.
- Other users' homes, other drives (`/media`, `/mnt`), the LocalLLM library/chat data/scripts and your
  desktop session (D-Bus, keyring, display) are hidden. Writes outside the allowed folders land in a
  throwaway in-memory folder and vanish.
- Network: the AI gets its own empty network, so no internet and none of this computer's ports.
  The coding agent reaches Ollama through a one-purpose relay (`linux_relay.py`).
- Fail closed: the self-test (`bash sandbox-check.sh` or `python3 localllm.py sandbox-check`) runs on
  every start, and the AI terminal is disabled if any check fails.
- Ubuntu 24.04+ blocks the kernel feature bubblewrap needs unless AppArmor allows it. Setup installs a
  small profile, `/etc/apparmor.d/localllm-bwrap`, that allows it for `/usr/bin/bwrap` only. (This is
  how Ubuntu worked before 24.04 and how Flatpak runs; remove the file to undo.)
- There is no file lock on Linux (needs root), so the launcher is re-checked and re-sandboxed on every start.
