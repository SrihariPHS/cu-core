#!/bin/sh
# Builds tests/behind into build/CuBehind.app
set -e
cd "$(dirname "$0")/../.."
A=build/CuBehind.app/Contents
mkdir -p $A/MacOS
swiftc -O -swift-version 5 tests/behind/Behind.swift -o $A/MacOS/CuBehind
swiftc -O -swift-version 5 tests/behind/Above.swift -o build/above
cat > $A/Info.plist <<P
<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>dev.cu-core.behind</string><key>CFBundleName</key><string>CuBehind</string><key>CFBundleExecutable</key><string>CuBehind</string><key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>13.0</string></dict></plist>
P
codesign -s - --force build/CuBehind.app
