#!/usr/bin/env bash
# Build a universal coreuse binary, sign it with a stable identifier, and
# install it to ~/.local/bin/coreuse (backing up any previous install).
# Usage: scripts/install.sh [--sign-identity "<Developer ID ...>"]
set -euo pipefail
cd "$(dirname "$0")/.."

IDENTITY="Developer ID Application"
case " ${*:-} " in
  *" --sign-identity "*) IDENTITY="${2:-Developer ID Application}" ;;
esac
if ! security find-identity -v -p codesigning 2>/dev/null | grep -q "Developer ID"; then
  IDENTITY="-"  # ad-hoc: no Developer ID on this machine (TCC grants may need re-grant after rebuilds)
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> building arm64"
swift build -c release --arch arm64
cp .build/out/Products/Release/Coreuse "$TMP/coreuse-arm64" 2>/dev/null \
  || cp .build/release/Coreuse "$TMP/coreuse-arm64"
echo "==> building x86_64"
swift build -c release --arch x86_64
cp .build/out/Products/Release/Coreuse "$TMP/coreuse-x86_64" 2>/dev/null \
  || cp .build/release/Coreuse "$TMP/coreuse-x86_64"
echo "==> lipo universal"
lipo -create "$TMP/coreuse-arm64" "$TMP/coreuse-x86_64" -output "$TMP/coreuse"

echo "==> signing (identifier com.coreuse.server, identity: $IDENTITY)"
codesign --force --options runtime --timestamp \
  --identifier com.coreuse.server --sign "$IDENTITY" "$TMP/coreuse"

mkdir -p ~/.local/bin
if [ -e ~/.local/bin/coreuse ]; then
  cp ~/.local/bin/coreuse ~/.local/bin/coreuse.bak.$(date +%Y%m%d%H%M%S)
  echo "==> backed up previous ~/.local/bin/coreuse"
fi
cp "$TMP/coreuse" ~/.local/bin/.coreuse.tmp.$$
mv ~/.local/bin/.coreuse.tmp.$$ ~/.local/bin/coreuse
chmod +x ~/.local/bin/coreuse
codesign -dvv ~/.local/bin/coreuse 2>&1 | grep -E "Identifier|Signature" || true

echo "==> smoke: tools/list via stdio"
printf '%s\n%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"install-smoke","version":"0"}}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | ~/.local/bin/coreuse 2>/dev/null \
  | python3 -c "import sys,json; [print(' coreuse OK:', len(json.loads(l)['result']['tools']), 'tools') for l in sys.stdin if '\"id\":2' in l or '\"id\": 2' in l]"
echo "Installed: ~/.local/bin/coreuse"
echo "If Accessibility/Screen Recording later report false, re-grant for this binary in"
echo "System Settings > Privacy & Security (ad-hoc rebuilds change the CDHash)."
