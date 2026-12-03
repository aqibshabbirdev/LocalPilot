#!/bin/bash
# Builds MiniClaude.app (native SwiftUI) next to this script.
# It also copies the engine (*.py) and a Python runtime to ~/Library/Application Support/MiniClaude/runtime.
# Run it again after changing any .py file so the app uses the new code.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
APP="$ROOT/MiniClaude.app"

# The engine runs from Application Support, not from this folder: macOS protects ~/Documents and would
# block Python at startup with a hidden "access Documents?" prompt after every rebuild.
RUNTIME="$HOME/Library/Application Support/MiniClaude/runtime"
echo "→ Installing engine to $RUNTIME…"
mkdir -p "$RUNTIME"
cp "$ROOT"/{mini_claude,engine,guards,web,checkpoints,project,models,extensions}.py "$RUNTIME/"
if [ ! -x "$RUNTIME/.venv/bin/python" ]; then
  uv venv --python 3.12 "$RUNTIME/.venv" -q
  uv pip install --python "$RUNTIME/.venv/bin/python" -q mlx-lm
fi

echo "→ Building Swift app…"
(cd "$ROOT/app" && swift build -c release)

echo "→ Making icon…"
ICON_TMP="$(mktemp -d)"
swift "$ROOT/app/make_icon.swift" "$ICON_TMP/icon.png"
mkdir -p "$ICON_TMP/AppIcon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$ICON_TMP/icon.png" --out "$ICON_TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ICON_TMP/icon.png" --out "$ICON_TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICON_TMP/AppIcon.iconset" -o "$ICON_TMP/AppIcon.icns"

echo "→ Assembling $APP…"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$ROOT/app/.build/release/MiniClaude" "$APP/Contents/MacOS/MiniClaude"
cp "$ICON_TMP/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICON_TMP"

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Mini Claude</string>
  <key>CFBundleDisplayName</key><string>Mini Claude</string>
  <key>CFBundleIdentifier</key><string>local.miniclaude.app</string>
  <key>CFBundleExecutable</key><string>MiniClaude</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>EngineDir</key><string>$RUNTIME</string>
  <key>CFBundleDocumentTypes</key>
  <array><dict>
    <key>CFBundleTypeName</key><string>Any file</string>
    <key>CFBundleTypeRole</key><string>Viewer</string>
    <key>LSHandlerRank</key><string>Alternate</string>
    <key>LSItemContentTypes</key><array><string>public.data</string><string>public.content</string></array>
  </dict></array>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Mini Claude connects to model servers on your network (for example your Ubuntu PC) over SSH.</string>
  <key>NSAppTransportSecurity</key>
  <dict><key>NSAllowsArbitraryLoadsInWebContent</key><true/></dict>
</dict>
</plist>
EOF

codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "✓ Built $APP"
echo "  Open it with:  open \"$APP\"   (or drag it to /Applications)"
