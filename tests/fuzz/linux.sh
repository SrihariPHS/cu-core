# On Linux without a screen (the cu-cross container, the test runners): bash tests/fuzz/linux.sh <app> "<browser command>" [arguments of fuzz.py]. See DESIGN.md.
[ -d /etc/chromium.d ] && echo 'export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox"' > /etc/chromium.d/x; mkdir -p /tmp/ff
echo 'user_pref("datareporting.policy.firstRunURL", ""); user_pref("browser.shell.checkDefaultBrowser", false); user_pref("browser.preonboarding.enabled", false); user_pref("termsofuse.bypassNotification", true);' > /tmp/ff/user.js
export CU="${CU:-/target/release/cu}" CU_USER_LOG=/tmp/user.json; cat > /tmp/in.sh <<'I'
python3 tests/user_app.py >/dev/null 2>&1 & sleep 1
exec python3 ../tests/fuzz.py --user TheUser --app $1 --open "$2 {url}" "${@:3}"
I
timeout ${LIMIT:-100} $CU --space -- bash /tmp/in.sh "$@" 2>&1 | grep -vE "dbus|SpiReg"
exit ${PIPESTATUS[0]}
