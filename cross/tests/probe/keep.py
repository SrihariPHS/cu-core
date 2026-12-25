"""The user types in Chromium while 4 agents work in 4 GTK apps, one of them stopped for a while.  keep.py SECONDS [stop]"""
import http.server, json, os, random, signal, subprocess, sys, tempfile, threading, time
sys.path.insert(0, "/repo/cross/tests"); from client import Agent
secs = float(sys.argv[1]); stop = len(sys.argv) > 2; d = tempfile.mkdtemp(); here = "/repo/cross/tests"; got = [""]
PAGE = b"<title>Mine</title><textarea id=a autofocus></textarea><script>a.focus();a.oninput=()=>fetch('/',{method:'POST',body:a.value});setInterval(()=>a.focus(),300)</script>"
class H(http.server.BaseHTTPRequestHandler):
    def r(self, b): self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.r(PAGE)
    def do_POST(self): v = self.rfile.read(int(self.headers["Content-Length"])).decode(); got[0] = v if len(v) > len(got[0]) else got[0]; self.r(b"")
    def log_message(self, *a): pass
threading.Thread(target=http.server.HTTPServer(("127.0.0.1", 8950), H).serve_forever, daemon=True).start(); q = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()
apps = [subprocess.Popen(["/usr/bin/python3", f"{here}/gtk{3 + i % 2}_app.py", n], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/{n}"}, stdout=subprocess.DEVNULL, stderr=open(f"{d}/{n}.err", "w")) for i, n in enumerate(("Alpha", "Bravo", "Charlie", "Delta"))]; time.sleep(2)
br = subprocess.Popen(["chromium", "--no-sandbox", "--user-data-dir=" + d + "/c", "--no-first-run", "http://127.0.0.1:8950/"], **q); w = ""
for _ in range(100):
    w = sh("xdotool", "search", "--name", "Mine").split("\n")[-1]
    if w: break
    time.sleep(0.25)
time.sleep(2); sh("xdotool", "windowactivate", "--sync", w); time.sleep(1); go = [True]; typed = [0]
def user():
    while go[0]: sh("xdotool", "key", "abcdefghijklmnopqrstuvwxyz"[typed[0] % 26]); typed[0] += 1; time.sleep(0.05)
t = threading.Thread(target=user); t.start(); time.sleep(1.5); a0 = typed[0]; n = [0]; bad = []; end = time.time() + secs
def work(i, app):
    a = Agent(); r = random.Random(i)
    while time.time() < end:
        o = a.act(str(app.pid), {"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"x {n[0]}"}); n[0] += 1
        if o[1]: bad.append(o[0][:200])
        time.sleep(r.uniform(*((0.1, 0.8) if len(sys.argv) > 3 else (1, 3))))
    a.close()
def freeze():
    while time.time() < end - 4: time.sleep(3); apps[1].send_signal(signal.SIGSTOP); time.sleep(3); apps[1].send_signal(signal.SIGCONT)
ts = [threading.Thread(target=work, args=x) for x in enumerate(apps)] + ([threading.Thread(target=freeze)] if stop else []); [x.start() for x in ts]; [x.join() for x in ts]; time.sleep(1); b0 = typed[0]; h0 = len(got[0]); time.sleep(2); go[0] = False; t.join(); time.sleep(0.5)
print(f"RESULT 4 agents{' and a stopped app' if stop else ''}: {n[0]} acts, {len(bad)} errors {bad[:2]}; apps ended {[p.poll() for p in apps]}; the user's letters: {len(got[0])} of {typed[0]} arrived in all; after the last agent left {len(got[0]) - h0} of {typed[0] - b0}; pointers left {sh('xinput', 'list').count('cu ')}"); [print("RESULT   ", n, l.strip()[:230]) for n in ("Alpha", "Bravo", "Charlie", "Delta") for l in open(f"{d}/{n}.err").read().splitlines()[-9:] if l.strip() and "Gtk-WARNING" not in l]; sys.stdout.flush(); [p.kill() for p in apps]; br.kill(); os._exit(0)
