#!/bin/bash
# Double-click once to build "GPU Terminal.app" (a native Mac app) in this folder.
# Uses the free Xcode command line tools you already installed. Takes about a minute.
set -e
cd "$(dirname "$0")"
REPO="$(pwd)"
APP="$REPO/GPU Terminal.app"
echo "Building GPU Terminal.app ..."
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -O desktop/main.swift -o "$APP/Contents/MacOS/GPUTerminal" -framework Cocoa -framework WebKit
sed "s#__REPO__#$REPO#" desktop/Info.plist > "$APP/Contents/Info.plist"
# App icon
ICON=$(mktemp -d)/AppIcon.iconset
mkdir -p "$ICON"
for s in 16 32 128 256 512; do
  sips -z $s $s desktop/icon.png --out "$ICON/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) desktop/icon.png --out "$ICON/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICON" -o "$APP/Contents/Resources/AppIcon.icns" || true
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo ""
echo "Done. Opening GPU Terminal.app. Drag it to your Dock to keep it there."
echo "(Run this again only if the app's code changes. Price updates need nothing.)"
open "$APP"
