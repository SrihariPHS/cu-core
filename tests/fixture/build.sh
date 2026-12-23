#!/bin/sh
# Builds tests/fixture into build/CuFixture.app
set -e
cd "$(dirname "$0")/../.."
A=build/CuFixture.app/Contents
mkdir -p $A/MacOS
swiftc -O -swift-version 5 -parse-as-library tests/fixture/Fixture.swift -o $A/MacOS/CuFixture
cat > $A/Info.plist <<P
<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>dev.cu-core.fixture</string><key>CFBundleName</key><string>CuFixture</string><key>CFBundleExecutable</key><string>CuFixture</string><key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>14.0</string></dict></plist>
P
codesign -s - --force build/CuFixture.app
