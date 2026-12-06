#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
repo="$(cd ../../.. && pwd)"
swift build -c release
bin_dir="$(swift build -c release --show-bin-path)"
output="$(mktemp -d "$PWD/.build/flightdeck-app.XXXXXX")"
app="$output/Flightdeck.app"
runtime="$app/Contents/Resources/Runtime"
mkdir -p "$app/Contents/MacOS" "$runtime/src/rebalance/lib" "$runtime/src/flightdeck"
cp "$bin_dir/Flightdeck" "$app/Contents/MacOS/"
cp Runtime/src/flightdeck/*.py "$runtime/src/flightdeck/"
cp -R Runtime/web "$runtime/"
cp "$repo/src/rebalance/lib/git_ops.py" "$runtime/src/rebalance/lib/"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>Flightdeck</string>
  <key>CFBundleIdentifier</key><string>me.neochro.Flightdeck</string>
  <key>CFBundleName</key><string>Flightdeck</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
</dict>
</plist>
PLIST
codesign --force --sign - "$app"
codesign --verify --strict "$app"
printf '%s\n' "$app"
