#!/usr/bin/env python3
"""Five agents in Edge at once, behind the user's window: each in a browser of its own, and then all in one, each in its own window.
What counts is what the forms sent.      py tests/winedges.py win_app.exe          (CU = path of cu.exe)"""
import http.server, os, shutil, subprocess, sys, tempfile, threading, time, urllib.parse
from client import Agent, check, done
threading.Timer(240, lambda: (print("FAIL took too long", flush=True), os._exit(1))).start()
got = {}; d = tempfile.mkdtemp(); started = []; SIZES = ["Large", "Middle", "Small"]
class Shop(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); n = u.path.strip("/")
        if "remark" in q: got.setdefault(n, []).append((q["remark"], q.get("size"), q.get("gift")))
        b = f"<title>Shop {n}</title><h1>Shop {n}</h1><p>orders {len(got.get(n, []))}</p><form><label>Remark <input name=remark></label><label>Size <select name=size><option>Small<option>Middle<option>Large</select></label><label><input type=checkbox name=gift> Gift</label><button>Send</button></form>".encode()
        self.send_response(200); self.send_header("content-type", "text/html"); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Shop); threading.Thread(target=web.serve_forever, daemon=True).start(); at = f"127.0.0.1:{web.server_port}/"
edge = next(p for p in (os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe") for v in ("%ProgramFiles(x86)%", "%ProgramFiles%")) if os.path.exists(p))
def browser(name, page): started.append(subprocess.Popen([edge, f"--user-data-dir={d}\\{name}", "--no-first-run", "--no-default-browser-check", "--new-window", page])); return str(started[-1].pid)
def fill(app, name, own, took, rounds=3):
    a = Agent(); wrong = []; t = time.perf_counter()
    if own:
        o = a.act(app, {"key": "ctrl+n"}, {"key": "ctrl+l"}, {"type": at + name}, {"key": "enter"}, {"wait_for": f"Shop {name}"})
        if o[1]: wrong.append(o[0][:300])
    for r in range(rounds):
        o = a.act(app, {"click": "Remark"}, {"type": f"{name} round {r}"}, {"set": "Size", "value": SIZES[r]}, {"set": "Gift", "value": True}, {"click": "Send"}, {"wait_for": f"orders {r + 1}"})
        if o[1]: wrong.append(o[0][:300])
    if got.get(name) != [(f"{name} round {r}", SIZES[r], "on") for r in range(rounds)]: wrong.append(got.get(name))
    took[name] = (round(time.perf_counter() - t, 1), wrong); a.close()
def together(what, apps, names, own):
    took = {}; ts = [threading.Thread(target=fill, args=(a, n, own, took)) for a, n in zip(apps, names)]; t = time.perf_counter(); [x.start() for x in ts]; [x.join() for x in ts]
    check(len(took) == len(names) and not any(w for _, w in took.values()), f"{what}: every form sent as it should be ({time.perf_counter() - t:.1f} s)", took)
solo = browser("solo", at + "solo0"); time.sleep(8)
mine = os.path.join(d, "person.exe"); shutil.copy(sys.argv[1], mine); started.append(subprocess.Popen([mine, "user"], env={**os.environ, "CU_USER_LOG": os.path.join(d, "user.json")})); time.sleep(2)

def say(*a): print(*a, flush=True)
def wins(): return [x for x in Agent().tool("state", app=solo)[0].splitlines() if x.startswith("#")]
say("== one after another, ctrl+n"); keep = []
for i in range(3):
    a = Agent(); keep.append(a); n = f"seq{i}"; say(i, "sees", [x for x in a.tool("state", app=solo)[0].splitlines() if x.startswith("#")])
    for steps in ([{"key": "ctrl+n"}], [{"key": "ctrl+l"}, {"type": at + n}, {"key": "enter"}, {"wait_for": f"Shop {n}"}]):
        o = a.act(solo, *steps); say(i, o[1], round(o[2]), "ms |", o[0][:700].replace("\n", " | "))
say(got)
say("== at once, with open"); out = {}
def one(i):
    a = Agent(); n = f"open{i}"; o = a.tool("open", app=solo if len(sys.argv) > 2 else "msedge", file="http://" + at + n); r = [(o[1], o[0][:260])]
    for k in range(3):
        o = a.act(solo, {"click": "Remark"}, {"type": f"{n} round {k}"}, {"set": "Size", "value": SIZES[k]}, {"set": "Gift", "value": True}, {"click": "Send"}, {"wait_for": f"orders {k + 1}"}); r.append((o[1], o[0][:260]))
    out[n] = r
ts = [threading.Thread(target=one, args=(i,)) for i in range(5)]; t = time.perf_counter(); [x.start() for x in ts]; [x.join() for x in ts]; say(round(time.perf_counter() - t, 1), "s")
for n in sorted(out): say(n, got.get(n), out[n])
[subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True) for p in started]
try: done()
except SystemExit as e: sys.stdout.flush(); os._exit(e.code)
