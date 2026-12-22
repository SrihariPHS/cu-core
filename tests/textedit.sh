#!/bin/sh
# A private copy of TextEdit for tests: own name, own storage. Tests and models must never work next to real documents.
set -e
cd "$(dirname "$0")/.."
A=build/CuTextEdit.app
rm -rf $A && mkdir -p build && cp -R /System/Applications/TextEdit.app $A
for k in CFBundleName CFBundleDisplayName; do /usr/libexec/PlistBuddy -c "Delete :$k" $A/Contents/Info.plist 2>/dev/null || true; /usr/libexec/PlistBuddy -c "Add :$k string CuTextEdit" $A/Contents/Info.plist; done
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier dev.cu-core.textedit" $A/Contents/Info.plist
find $A/Contents/Resources -name "InfoPlist.*" -delete
cat > build/textedit.entitlements <<'P'
<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>com.apple.security.app-sandbox</key><true/><key>com.apple.security.files.user-selected.read-write</key><true/></dict></plist>
P
codesign -f -s - --entitlements build/textedit.entitlements $A 2>/dev/null
echo "built $A"
