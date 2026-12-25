#!/bin/sh
# Builds tests/strange into build/CuStrange.app
set -e
cd "$(dirname "$0")/../.."
A=build/CuStrange.app/Contents
mkdir -p $A/MacOS
swiftc -O -swift-version 5 tests/strange/Strange.swift -o $A/MacOS/CuStrange
cat > $A/Info.plist <<P
<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>dev.cu-core.strange</string><key>CFBundleName</key><string>CuStrange</string><key>CFBundleExecutable</key><string>CuStrange</string><key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>13.0</string><key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict><key>CFBundleDocumentTypes</key><array><dict><key>CFBundleTypeName</key><string>public.plain-text</string><key>LSItemContentTypes</key><array><string>public.plain-text</string></array><key>CFBundleTypeRole</key><string>Editor</string><key>LSHandlerRank</key><string>None</string><key>NSDocumentClass</key><string>Paper</string></dict></array></dict></plist>
P
codesign -s - --force build/CuStrange.app
