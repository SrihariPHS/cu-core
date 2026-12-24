# Inside the cu-cross container: bash tests/fuzz/linux.sh <app> "<browser command>" [arguments of fuzz.py]. See DESIGN.md.
echo 'export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox"' > /etc/chromium.d/x; mkdir -p /tmp/ff; mkdir -p /tmp/ff; export CU=/target/release/cu; cat > /tmp/in.sh <<'I'
python3 tests/user_app.py >/dev/null 2>&1 & sleep 1
exec python3 ../tests/fuzz.py --app $1 --open "$2 {url}" "${@:3}"
I
timeout 100 $CU --space -- bash /tmp/in.sh "$@" 2>&1 | grep -vE "dbus|SpiReg"
