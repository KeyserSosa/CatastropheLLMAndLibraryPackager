# Use the offline software library from this shell:   source ~/Projects/LocalLLM/software/offline-env.sh
# Online: tools still use the internet but prefer the local copies. Offline: they use only the local copies.
_LL_SW="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd -P)"
export HOMEBREW_CACHE="$_LL_SW/brew-cache" HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1
export UV_PYTHON_INSTALL_DIR="$_LL_SW/python/pythons"
export PIP_FIND_LINKS="$_LL_SW/python/wheels $_LL_SW/python/sdists" UV_FIND_LINKS="$_LL_SW/python/wheels"
export npm_config_cache="$_LL_SW/npm/cache" LOCALLLM_SOFTWARE="$_LL_SW"
for _d in "$_LL_SW/tools/bin" "$_LL_SW/node/host/bin" "$_LL_SW/bin"; do   # last = first on PATH (arduino-cli wrapper)
  [ -d "$_d" ] && case ":$PATH:" in *":$_d:"*) ;; *) export PATH="$_d:$PATH";; esac
done
if [ -z "${LOCALLLM_FORCE_OFFLINE:-}" ] && curl -s -m 3 -o /dev/null https://pypi.org/simple/; then
  export npm_config_prefer_offline=true; unset PIP_NO_INDEX UV_OFFLINE npm_config_offline
  echo "Offline library ready (online: local copies preferred)."
else
  export PIP_NO_INDEX=1 UV_OFFLINE=1 npm_config_offline=true
  echo "Offline library ready (offline: using local copies only)."
fi
