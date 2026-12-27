#!/bin/bash
# Builds LocalLLM.app (menu bar icon) from LocalLLM.swift, turns on "Start at Login", and launches it.
# Needs Apple's Command Line Tools (for swiftc); if missing, macOS offers to install them.
set -u
DIR="$(cd "$(dirname "$0")/.." && pwd -P)"
APP="$DIR/LocalLLM.app"
if ! xcrun --find swiftc >/dev/null 2>&1; then
  echo "!! The menu bar app needs Apple's Command Line Tools. Installing them (a window will open)…"
  xcode-select --install 2>/dev/null
  echo "   When that finishes, run: bash $DIR/menubar/build.sh"
  exit 1
fi
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$DIR/logs"
cat > "$APP/Contents/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>LocalLLM</string>
  <key>CFBundleDisplayName</key><string>Offline LLM + Data</string>
  <key>CFBundleIdentifier</key><string>com.localllm.menubar</string>
  <key>CFBundleExecutable</key><string>LocalLLM</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
  <key>LocalLLMDir</key><string>$DIR</string>
</dict></plist>
P
echo "Building the menu bar app…"
if ! xcrun swiftc -O -o "$APP/Contents/MacOS/LocalLLM" "$DIR/menubar/LocalLLM.swift" -framework AppKit 2>&1 | tee "$DIR/logs/menubar-build.log"; then :; fi
[ -x "$APP/Contents/MacOS/LocalLLM" ] || { echo "!! Build failed; see logs/menubar-build.log"; exit 1; }
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
# Start at login (toggle it off from the menu any time)
PL=~/Library/LaunchAgents/com.localllm.menubar.plist
if [ ! -f "$PL" ] && [ "${1:-}" != "--no-login" ]; then
  mkdir -p ~/Library/LaunchAgents
  cat > "$PL" <<L
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.localllm.menubar</string>
  <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-a</string><string>$APP</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
L
fi
pkill -x LocalLLM 2>/dev/null; sleep 1
open "$APP"
echo "✓ LocalLLM is in your menu bar (book icon, top right). It starts at login; change that from its menu."
