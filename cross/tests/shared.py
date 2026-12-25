#!/usr/bin/env python3
"""The user types in one window of Edge while an agent works in another window of the same Edge. All windows of one browser share one
keyboard focus, so whatever takes it for the agent takes it from the user.   python tests/shared.py [rounds]   (CU = path of cu.exe)"""
import ctypes, glob, http.server, os, statistics, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 4; d = tempfile.mkdtemp(); u = ctypes.windll.user32; u.GetForegroundWindow.restype = ctypes.c_void_p
MINE = "<title>Mine</title><textarea id=a autofocus style='width:90%;height:300px'></textarea><script>a.focus();a.oninput=()=>fetch('/',{method:'POST',body:a.value})</script>"
WORK = "<title>Work</title><button onclick='n.textContent=++c'>Count</button><p id=n>0</p><input aria-label=Title onchange='s.textContent=\"saved \"+value'><input aria-label=Other><p id=s>nothing saved</p><script>c=0</script>"
got = [""]
class Page(http.server.BaseHTTPRequestHandler):
    def reply(self, b): self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.reply((WORK if "work" in self.path else MINE).encode())
    def do_POST(self): got[0] = self.rfile.read(int(self.headers["Content-Length"])).decode(); self.reply(b"")
    def log_message(self, *a): pass
server = http.server.HTTPServer(("127.0.0.1", 0), Page); threading.Thread(target=server.serve_forever, daemon=True).start(); at = f"http://127.0.0.1:{server.server_port}/"
edge = next(p for v in ("%ProgramFiles(x86)%", "%ProgramFiles%") for p in glob.glob(os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe")))
start = lambda url: subprocess.Popen([edge, "--user-data-dir=" + d + r"\edge", "--no-first-run", "--no-default-browser-check", "--new-window", url])
first = start(at); app = str(first.pid); g = Agent(); state = lambda **k: g.tool("state", app=app, window="Work", **k)[0]
def until(ok, s=30):
    end = time.time() + s
    while time.time() < end and not ok(): time.sleep(0.2)
    return ok()
until(lambda: "TextArea" in g.tool("state", app=app)[0]); start(at + "work"); until(lambda: '"Count"' in state())
h = Agent(); h.act(app, {"window": "Mine"}, {"focus": True}); h.close(); time.sleep(1); mine = u.GetForegroundWindow()

class K(ctypes.Structure): _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]
class I(ctypes.Structure): _fields_ = [("type", ctypes.c_ulong), ("k", K), ("pad", ctypes.c_byte * 8)]
typed, run, away = [], [True], []
def person():
    while run[0]:
        c = "abcdefghijklmnopqrstuvwxyz"[len(typed) % 26]; typed.append(c)
        for up in (0, 2): i = I(1, K(ord(c.upper()), 0, up, 0, None)); u.SendInput(1, ctypes.byref(i), ctypes.sizeof(I))
        time.sleep(0.05)
def look():
    was = mine
    while run[0]:
        now = u.GetForegroundWindow()
        if now != was and now != mine: away.append(time.time())
        was = now; time.sleep(0.004)
threads = [threading.Thread(target=x) for x in (person, look)]; [t.start() for t in threads]; time.sleep(1.5)
steps = {"click": [{"click": "Count"}], "set": [{"set": "Title", "value": "from the agent"}], "type": [{"click": "Other"}, {"type": "typed by the agent"}], "key": [{"click": "Title"}, {"key": "end"}, {"key": "backspace"}], "double click": [{"double_click": "Count"}]}
took, errors, said = {k: [] for k in steps}, {k: 0 for k in steps}, {}
for turn in range(rounds):
    for name, s in steps.items():
        # Every other time it does not say which window it means: that is its own one still.
        o = g.act(app, *([{"window": "Work"}] if turn % 2 else []), *s); took[name].append(o[2]); errors[name] += o[1]; said.setdefault((name, o[1]), o[0]); time.sleep(0.4)
run[0] = False; [t.join() for t in threads]; time.sleep(0.7)

# What the user's box has: their letters in order, some perhaps missing, and what is not theirs.
i = lost = 0; stray = ""; text = got[0]; j = 0; marks = ("typed by the agent", "from the agent")
while j < len(text):
    m = next((m for m in marks if text.startswith(m, j)), None)
    if m: stray += m; j += len(m); continue
    k = next((k for k in range(i, min(i + 25, len(typed))) if typed[k] == text[j]), None)
    if k is None: stray += text[j]
    else: lost += k - i; i = k + 1
    j += 1
lost += len(typed) - i; screen = state(); field = lambda n: next((l.split(' = "', 1)[1].split('"')[0] for l in screen.splitlines() if f'TextField "{n}" = "' in l), "")
print(f"RESULT letters lost {lost} of {len(typed)}; strange text in the user's box {stray!r}; front lost {len(away)}x; the agent's boxes {field('Title')!r} and {field('Other')!r}; errors {errors} of {rounds} each; ms " + ", ".join(f"{k} {statistics.median(v):.0f}" for k, v in took.items()), flush=True)
for (name, bad), o in said.items(): print(f"SAID {name}{' (error)' if bad else ''}: {o[:420]!r}")
check(lost == 0, "all the user's letters arrived", (lost, len(typed)))
check(not stray, "nothing of the agent's is in the user's box", stray)
check(not away, "the user's window stayed in front", len(away))
check('"saved from the agent"' in screen, "the page took note of what was set", screen)
check(errors["click"] + errors["set"] + errors["type"] == 0, "click, set and type work without the keyboard", {k: o for k, o in said.items() if k[1]})
check(field("Title").startswith("from the age") and field("Title") in "from the agent" and field("Other") == "typed by the agent" * rounds, "what the agent wrote is in its own boxes, and nothing else", (field("Title"), field("Other")))
for k in ("key", "double click"): check(errors[k] == rounds and "share one keyboard" in said.get((k, True), ""), f"a {k} is refused, and the answer says why", said.get((k, True), said.get((k, False))))
o = g.act(app, {"window": "Work"}, {"click": "Title"}, {"key": "end"}, {"key": "backspace"}, foreground=True)
check(not o[1] and 'Title" = "from the agen"' in state(), "with foreground:true keys work", o[0])
g.close(); first.kill(); done()
