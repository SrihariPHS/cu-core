"""Which of the user's own letters reach the user's own browser before, during and after an agent's act in another app.
   cu --space -- python3 /s/keys.py chromium|electron|firefox|two [seconds after]"""
import http.server, json, os, subprocess, sys, tempfile, threading, time
sys.path.insert(0, "/repo/cross/tests"); from client import Agent
which = sys.argv[1]; after = float(sys.argv[2]) if len(sys.argv) > 2 else 8; d = tempfile.mkdtemp(); got = [""]; came = []; started = []
PAGE = b"<title>Mine</title><textarea id=a autofocus style='width:90%;height:300px'></textarea><script>a.focus();a.oninput=()=>fetch('/',{method:'POST',body:a.value});setInterval(()=>a.focus(),300)</script>"
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(PAGE))); self.end_headers(); self.wfile.write(PAGE)
    def do_POST(self): v = self.rfile.read(int(self.headers["Content-Length"])).decode(); now = time.time(); came.extend((now, c) for c in v[len(got[0]):]); got[0] = v if len(v) > len(got[0]) else got[0]; self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def log_message(self, *a): pass
s = http.server.ThreadingHTTPServer(("127.0.0.1", 8950), H); threading.Thread(target=s.serve_forever, daemon=True).start()
quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()
here = "/repo/cross/tests"; started.append(subprocess.Popen(["/usr/bin/python3", here + "/gtk3_app.py", "Alpha"], env={**os.environ, "CU_FIXTURE_LOG": d + "/a"}, **quiet)); time.sleep(1.5)
url = "http://127.0.0.1:8950/"
if which == "electron":
    os.makedirs(d + "/app"); open(d + "/app/package.json", "w").write('{"name":"mine","main":"m.js"}'); open(d + "/app/m.js", "w").write(f"const {{app,BrowserWindow}}=require('electron');app.whenReady().then(()=>new BrowserWindow({{width:900,height:700}}).loadURL('{url}'))")
    cmd = ["/s/electron/electron", "--no-sandbox", "--disable-gpu", d + "/app"]
else: cmd = {"chromium": ["chromium", "--no-sandbox", "--user-data-dir=" + d + "/c", "--no-first-run", url], "firefox": ["firefox-esr", "--no-remote", "--profile", "/tmp/ff", url]}[which]
os.makedirs("/tmp/ff", exist_ok=True); started.append(subprocess.Popen(cmd, **quiet)); w = ""
for _ in range(120):
    w = sh("xdotool", "search", "--name", "Mine").split("\n")[-1]
    if w: break
    time.sleep(0.25)
time.sleep(2); sh("xdotool", "windowactivate", "--sync", w); time.sleep(1); typed = []; go = [True]
def user():
    i = 0
    while go[0]: c = "abcdefghijklmnopqrstuvwxyz"[i % 26]; typed.append((time.time(), c)); sh("xdotool", "key", c); i += 1; time.sleep(0.04)
t = threading.Thread(target=user); t.start(); time.sleep(2); marks = [("before", time.time())]
g = Agent(); g.tool("state", app="Alpha"); marks.append(("after state only", time.time())); time.sleep(1.5); took = []
for i in range(3): marks.append((f"act {i + 1}", time.time())); o = g.act("Alpha", {"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"agent {i}"}); took.append(round(o[2])); marks.append((f"after act {i + 1}", time.time())); time.sleep(after if i == 2 else 2)
marks.append(("agent has left", time.time())); g.close(); time.sleep(2); go[0] = False; t.join(); time.sleep(0.5)
# Each letter that came belongs to the last one typed like it, no more than a second before (the alphabet takes longer).
hit = [False] * len(typed); stray = 0
for at, c in came:
    i = next((i for i in range(len(typed) - 1, -1, -1) if typed[i][1] == c and typed[i][0] <= at and not hit[i]), None)
    if i is None or at - typed[i][0] > 1: stray += 1
    else: hit[i] = True
print(f"RESULT {which}: {sum(hit)} of {len(typed)} letters arrived, {stray} not matched; acts took {took} ms, errors {o[1]}, the agent's text {json.load(open(d + '/a')).get('search')!r}")
ends = [m[1] for m in marks[1:]] + [time.time()]
for (name, a), b in zip(marks, ends): x = [h for (at, _), h in zip(typed, hit) if a <= at < b]; print(f"RESULT    {name:18} {b - a:5.1f} s  {sum(x):3} of {len(x):3} arrived")
early = [h for (at, _), h in zip(typed, hit) if at < marks[0][1]]; print(f"RESULT    {'start':18}        {sum(early):3} of {len(early):3} arrived"); sys.stdout.flush()
[p.kill() for p in started]; os._exit(0)
