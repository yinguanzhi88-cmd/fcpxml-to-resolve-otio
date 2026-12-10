#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="FCPXML2OTIO"
APP_BUNDLE="$ROOT_DIR/dist/${APP_NAME}.app"
CONTENTS="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
ICONSET_DIR="$ROOT_DIR/build/AppIcon.iconset"

rm -rf "$APP_BUNDLE" "$ROOT_DIR/build"
mkdir -p "$MACOS_DIR" "$RES_DIR" "$ROOT_DIR/build"

if [ -d "/Applications/Xcode.app/Contents/Developer" ]; then
  export DEVELOPER_DIR="/Applications/Xcode.app/Contents/Developer"
fi

echo "1/4 Generating AppIcon.icns..."
swift "$ROOT_DIR/Resources/make_icon.swift" "$ICONSET_DIR"
iconutil -c icns "$ICONSET_DIR" -o "$RES_DIR/AppIcon.icns"

echo "2/4 Compiling Swift application (Universal: arm64 + x86_64)..."
COMMON_SWIFT_FLAGS=(
  -O
  -swift-version 5
  -framework AppKit
  -framework SwiftUI
  -framework UniformTypeIdentifiers
)
SWIFT_SOURCES=(
  "$ROOT_DIR/Sources/Models.swift"
  "$ROOT_DIR/Sources/ConverterRunner.swift"
  "$ROOT_DIR/Sources/AppState.swift"
  "$ROOT_DIR/Sources/ContentView.swift"
  "$ROOT_DIR/Sources/FCPXML2OTIOApp.swift"
)
swiftc "${COMMON_SWIFT_FLAGS[@]}" -target arm64-apple-macosx13.0 "${SWIFT_SOURCES[@]}" -o "$ROOT_DIR/build/${APP_NAME}_arm64"
swiftc "${COMMON_SWIFT_FLAGS[@]}" -target x86_64-apple-macosx13.0 "${SWIFT_SOURCES[@]}" -o "$ROOT_DIR/build/${APP_NAME}_x86_64"
lipo -create "$ROOT_DIR/build/${APP_NAME}_arm64" "$ROOT_DIR/build/${APP_NAME}_x86_64" -output "$MACOS_DIR/${APP_NAME}"

echo "3/4 Copying Info.plist & fcpxml_to_otio.py..."
cp "$ROOT_DIR/Resources/Info.plist" "$CONTENTS/Info.plist"
cp "$ROOT_DIR/Resources/fcpxml_to_otio.py" "$RES_DIR/fcpxml_to_otio.py"
chmod +x "$RES_DIR/fcpxml_to_otio.py"

echo "4/4 Ad-hoc codesigning .app bundle..."
codesign --force --deep --sign - "$APP_BUNDLE"

echo "Built successfully: $APP_BUNDLE"
