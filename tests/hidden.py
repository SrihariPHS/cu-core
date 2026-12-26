#!/usr/bin/env python3
"""Pages that nobody can see when cu reads them for the first time: Chrome windows that Stage Manager has parked behind Finder.

    CU_SOCK=~/.cu/dev.sock python3 tests/hidden.py [how many]

Judged by what the page says of itself. Without Stage Manager the windows stay in view and there is nothing to test.
"""
import http.server, json, os, shutil, socket, subprocess, sys, tempfile, threading, time

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; N = int(sys.argv[1]) if len(sys.argv) > 1 else 5; failed = 0
if not os.path.exists(CHROME): print("skipped: no Chrome"); sys.exit()
PAGE = b"<title>Hidden</title><h1>Hidden page</h1><button onclick=\"fetch('/pressed'+location.pathname);this.textContent='Thank you'\">Press me</button><script>const tell=()=>fetch('/says'+location.pathname+'?'+document.visibilityState,{keepalive:true});document.addEventListener('visibilitychange',tell);tell();setInterval(tell,200)</script>"
says, pressed = {}, []
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/says"): k, v = self.path[5:].split("?"); says[k] = v
        if self.path.startswith("/pressed"): pressed.append(self.path[8:])
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(PAGE)
    def log_message(self, *a): pass
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler); threading.Thread(target=server.serve_forever, daemon=True).start()
def tool(name, **args):
    """Every question is from an agent of its own."""
    s = socket.socket(socket.AF_UNIX); s.connect(os.path.expanduser(os.environ.get("CU_SOCK", "~/.cu/dev.sock"))); f = s.makefile("rw")
    f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; s.close(); return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def front(): return subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900]), flush=True); failed += not ok

D = tempfile.mkdtemp(prefix="cu-hidden-"); pages = []
try:
    for i in range(N):
        pages.append(subprocess.Popen([CHROME, f"--user-data-dir={D}/{i}", "--no-first-run", "--no-default-browser-check", "--new-window", f"http://127.0.0.1:{server.server_address[1]}/{i}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        stop = time.time() + 15
        while f"/{i}" not in says and time.time() < stop: time.sleep(0.05)
    time.sleep(1); subprocess.run(["open", D]); time.sleep(1)  # a window of Finder, or Stage Manager leaves the last one where it is
    stop = time.time() + 10  # Stage Manager takes its time with several
    while time.time() < stop and any(says.get(f"/{i}") != "hidden" for i in range(N)): time.sleep(0.1)
    time.sleep(1)
    hidden = [i for i in range(N) if says.get(f"/{i}") == "hidden"]
    print(f"{len(hidden)} of {N} pages reported hidden, {sum(v == 'visible' for v in says.values())} visible")
    if any(says.get(f"/{i}") not in ("visible", "hidden") or p.poll() is not None for i, p in enumerate(pages)):
        sys.exit("FAIL a browser did not start or report its visibility")
    if not hidden: print("skipped: the windows are in view behind Finder"); sys.exit()
    away, watching = [], [True]
    def look():
        while watching[0]: away.append(front()); time.sleep(0.02)
    t = threading.Thread(target=look); t.start()
    try:
        seen = {i: tool("state", app=str(pages[i].pid)) for i in hidden}
        good = [i for i in hidden if "Press me" in seen[i][0]]; ms = sorted(seen[i][2] for i in hidden)
        check(len(good) == len(hidden), f"the first look at a hidden page shows it: {len(good)} of {len(hidden)} ({ms[len(ms) // 2]:.0f} ms, at most {ms[-1]:.0f})", next((seen[i][0] for i in hidden if i not in good), ""))
        done = {i: tool("act", app=str(pages[i].pid), steps=[{"click": "Press me"}, {"wait_for": "Thank you"}]) for i in hidden}
        ok = [i for i in hidden if not done[i][1] and pressed.count(f"/{i}") == 1]
        check(len(ok) == len(hidden), f"and its button is pressed once: {len(ok)} of {len(hidden)}", next((done[i][0] for i in hidden if i not in ok), ""))
    finally:
        watching[0] = False; t.join()
    check(len(set(away)) == 1, f"Finder stayed in front ({len(away)} looks)", set(away))
finally:
    for p in pages: p.terminate()
    for p in pages: p.wait(10)
    time.sleep(0.5); shutil.rmtree(D, ignore_errors=True)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
