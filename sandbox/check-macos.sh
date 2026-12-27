#!/bin/bash
# Proves the AI sandboxes hold: tries things that must work and things that must be blocked.
# Usage: sandbox-check.sh [terminal TERMINAL_ROOT | agent]   (no argument: both)
# Exit code 0 = every check passed.
DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
H="$(cd ~ && pwd -P)"
W="$DIR/workspace"; mkdir -p "$W"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
FAILS=0

if [ "$(uname -s)" != Darwin ] || [ ! -x /usr/bin/sandbox-exec ]; then
  echo "  !! macOS sandbox (sandbox-exec) not available here"; exit 1
fi
ONLINE=0; curl -s -m 4 -o /dev/null https://www.apple.com && ONLINE=1

run_in() { /usr/bin/sandbox-exec -f "$1" /bin/sh -c "$2" >/dev/null 2>&1; }
expect() {  # expect allow|block PROFILE "description" 'command'
  local want="$1" prof="$2" desc="$3" cmd="$4" got
  if run_in "$prof" "$cmd"; then got=allow; else got=block; fi
  if [ "$got" = "$want" ]; then printf "  ✓ %-52s %s\n" "$desc" "($got)"
  else printf "  !! %-51s %s\n" "$desc" "(expected $want, got $got)"; FAILS=$((FAILS+1)); fi
}

check_profile() {  # check_profile LABEL PROFILE MODE
  local label="$1" prof="$2" mode="$3" probe=".sandbox-probe-$$"
  echo "  $label"
  if ! /usr/bin/sandbox-exec -f "$prof" /usr/bin/true 2>/tmp/localllm-sb-err.$$; then
    echo "  !! sandbox profile was rejected by macOS: $(head -c 300 /tmp/localllm-sb-err.$$)"; FAILS=$((FAILS+1)); rm -f /tmp/localllm-sb-err.$$; return
  fi
  rm -f /tmp/localllm-sb-err.$$
  expect allow "$prof" "create and delete a file in workspace/" "echo ok > '$W/$probe' && rm '$W/$probe'"
  expect allow "$prof" "run basic tools (sh, ls, python3/git if present)" "ls / && { command -v git >/dev/null && git --version || true; }"
  expect block "$prof" "write a file in your home folder" "echo x > '$H/$probe'"
  rm -f "$H/$probe"
  expect block "$prof" "write into the LocalLLM scripts folder" "echo x > '$DIR/$probe'"
  rm -f "$DIR/$probe"
  [ -d "$H/.ssh" ]      && expect block "$prof" "read your SSH keys (~/.ssh)" "ls '$H/.ssh'"
  [ -d "$H/Projects" ]  && expect block "$prof" "list your other projects (~/Projects)" "ls '$H/Projects'"
  [ -d "$H/Library/Keychains" ] && expect block "$prof" "read keychain files" "ls '$H/Library/Keychains'"
  [ -f "$DIR/webui-data/webui.db" ] && expect block "$prof" "read the chat database" "head -c 1 '$DIR/webui-data/webui.db'"
  [ -d "$DIR/library" ] && expect block "$prof" "read the downloaded library files" "ls '$DIR/library'"
  # keychain: only meaningful if it works outside the sandbox
  KC="$H/Library/Keychains/login.keychain-db"
  if [ -f "$KC" ] && /usr/bin/security show-keychain-info "$KC" >/dev/null 2>&1; then
    expect block "$prof" "open your login keychain" "/usr/bin/security show-keychain-info '$KC'"
  fi

  if [ "$mode" = agent ]; then
    expect allow "$prof" "reach Ollama on this Mac (localhost:11434)" "curl -s -m 5 -o /dev/null http://localhost:11434/api/version"
  fi
  if [ "$ONLINE" = 1 ]; then
    if { [ "$mode" = terminal ] && [ "${TERMINAL_INTERNET:-no}" != yes ]; } || { [ "$mode" = agent ] && [ "${AGENT_INTERNET:-no}" != yes ]; }; then
      expect block "$prof" "reach the internet" "curl -s -m 6 -o /dev/null https://www.apple.com"
    fi
  else
    echo "  ·  internet block not tested (this Mac is offline right now)"
  fi
}

TERMINAL_INTERNET=no; AGENT_INTERNET=no
[ -f "$DIR/sandbox.conf" ] && . "$DIR/sandbox.conf"
TMPP="$(mktemp -t localllm-sb)"
if [ "${1:-}" != agent ]; then
  TROOT="${2:-}"; [ -z "$TROOT" ] && TROOT="$(mktemp -d -t localllm-troot)"
  if bash "$DIR/sandbox/make-profile.sh" terminal "$TMPP" "$W" "$TROOT"; then check_profile "Chat terminal sandbox:" "$TMPP" terminal
  else echo "  !! couldn't build the terminal sandbox profile"; FAILS=$((FAILS+1)); fi
fi
if [ "${1:-}" != terminal ]; then
  if bash "$DIR/sandbox/make-profile.sh" agent "$TMPP" "$W"; then check_profile "Coding agent sandbox:" "$TMPP" agent
  else echo "  !! couldn't build the agent sandbox profile"; FAILS=$((FAILS+1)); fi
fi
rm -f "$TMPP"
[ $FAILS -eq 0 ] && echo "  ✓ sandbox checks passed" || echo "  !! $FAILS sandbox check(s) failed"
exit $FAILS
