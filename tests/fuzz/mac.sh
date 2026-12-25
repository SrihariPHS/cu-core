#!/bin/sh
# tests/fuzz.py on a Mac:  sh tests/fuzz/mac.sh chrome|webkit|swiftui|appkit [arguments of fuzz.py]     (CU, CU_SOCK as for the other tests)
set -e; cd "$(dirname "$0")/../.."; look=$1; shift; A=build/CuFuzz.app/Contents; export CU="${CU:-build/cu}"
if [ $look = chrome ]; then d=$(mktemp -d "${TMPDIR:-/tmp}/cu-fuzz-XXXX"); trap 'sleep 1; rm -rf "$d"' EXIT
  python3 tests/fuzz.py --open "'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --user-data-dir=$d --no-first-run --no-default-browser-check --new-window {url}" "$@"; exit; fi
if [ ! $A/MacOS/CuFuzz -nt tests/fuzz/Fuzz.swift ]; then mkdir -p $A/MacOS; swiftc -O -swift-version 5 tests/fuzz/Fuzz.swift -o $A/MacOS/CuFuzz
  echo '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>dev.cu-core.fuzz</string><key>CFBundleName</key><string>CuFuzz</string><key>CFBundleExecutable</key><string>CuFuzz</string><key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>14.0</string><key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict></dict></plist>' > $A/Info.plist; codesign -s - --force build/CuFuzz.app 2>/dev/null; fi
[ $look = webkit ] || tabs=--tabs
python3 tests/fuzz.py --open "env CU_FUZZ_LOOK=$look CU_FUZZ_URL={url} $A/MacOS/CuFuzz" $tabs "$@"
