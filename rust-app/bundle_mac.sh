#!/bin/bash
# Wraps the Rust binary in a macOS .app (bundle id, Local Network permission text).
set -euo pipefail
cd "$(dirname "$0")"
# TARGET=x86_64-apple-darwin builds for Intel Macs (cross-compiled); default is this Mac's own CPU
if [ -n "${TARGET:-}" ]; then
  cargo build --release --target "$TARGET"; BIN="target/$TARGET/release/localpilot"
else
  cargo build --release; BIN=target/release/localpilot
fi
APP=LocalPilot.app
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
cp "$BIN" "$APP/Contents/MacOS/localpilot"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>LocalPilot</string>
  <key>CFBundleIdentifier</key><string>local.localpilot.app</string>
  <key>CFBundleExecutable</key><string>localpilot</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>LSMinimumSystemVersion</key><string>10.15</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>LocalPilot connects to model servers on your network over SSH.</string>
</dict></plist>
PLIST
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "✓ Built $(pwd)/$APP"
