#!/usr/bin/env python3
"""Several agents at once: different apps, the same app in different windows, foreground turns, cancelling.

    CU_SOCK=~/.cu/dev.sock python3 tests/agents.py
"""
import json, os, re, socket, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0: sys.exit("not started: Calculator is open, and these tests use and quit it")
SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))
dir = tempfile.mkdtemp(prefix="cu-agents"); LOG = dir + "/fixture.json"; failed = 0

class Agent:
    def __init__(self, name):
        self.s = socket.socket(socket.AF_UNIX); self.s.connect(SOCK); self.f = self.s.makefile("rw"); self.n = 0
        self.send("initialize", {"clientInfo": {"name": name}, "protocolVersion": "2025-06-18", "capabilities": {}}); self.read()
    def send(self, method, params, id=True):
        self.n += bool(id); m = {"jsonrpc": "2.0", "method": method, "params": params}
        if id: m["id"] = self.n
        self.f.write(json.dumps(m) + "\n"); self.f.flush()
    def read(self): return json.loads(self.f.readline())["result"]
    def tool(self, name, **args): self.send("tools/call", {"name": name, "arguments": args}); r = self.read(); return r["content"][0]["text"], r["isError"]
    def act(self, app, *steps, **kw): return self.tool("act", app=app, steps=list(steps), **kw)

def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900])); failed += not ok
def front(a): return next((l.split(" [")[0] for l in a.tool("apps")[0].splitlines() if l.endswith(" front")), "?")
def together(*jobs):
    out = [None] * len(jobs)
    def run(i): out[i] = jobs[i]()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(len(jobs))]; t = time.time()
    [x.start() for x in ts]; [x.join() for x in ts]; return out, time.time() - t

subprocess.run(["pkill", "-x", "CuFixture"]); time.sleep(0.4)
subprocess.run(["open", "-g", "--env", "CU_FIXTURE_LOG=" + LOG, ROOT + "/build/CuFixture.app"], check=True); time.sleep(1.5)
subprocess.run(["pkill", "-f", "CuTextEdit.app"]); time.sleep(0.4); subprocess.run(["open", "-g", "-F", "-a", ROOT + "/build/CuTextEdit.app"], check=True); time.sleep(1)
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
a, b, c = Agent("ada"), Agent("ben"), Agent("cy")
one, two = dir + "/one.txt", dir + "/two.txt"; open(one, "w").write("ONE\n"); open(two, "w").write("TWO\n")

# Two agents, one app, a document each: every edit must land in its own window.
ra, rb = a.tool("open", app="CuTextEdit", file=one), b.tool("open", app="CuTextEdit", file=two)
check('"ONE' in ra[0] and '"TWO' in rb[0], "each agent gets the window of the document it opened", (ra, rb))
sa, sb = a.tool("state", app="CuTextEdit")[0], b.tool("state", app="CuTextEdit")[0]
check('"ONE' in sa and "TWO" not in sa.split("# window")[-1] and '"TWO' in sb, "each keeps seeing its own window", (sa[:300], sb[:300]))
area = lambda s: re.search(r"^(e\d+) TextArea", s, re.M).group(1)
refused = []
def edits(agent, id, word):
    for i in range(6):
        r = agent.act("CuTextEdit", {"click": id}, {"key": "cmd+down"}, {"type": f"{word}{i} "})
        if r[1]: refused.append(r[0][:200])
    return agent.act("CuTextEdit", {"key": "cmd+s"})
together(lambda: edits(a, area(sa), "a"), lambda: edits(b, area(sb), "b")); time.sleep(0.6)
ta, tb = open(one).read(), open(two).read()
check(ta.split() == ["ONE"] + [f"a{i}" for i in range(6)] and tb.split() == ["TWO"] + [f"b{i}" for i in range(6)], "simultaneous edits and saves stay in their own documents", (ta, tb))
check(not refused, "and none of them is refused, though the windows lie over each other", refused)
# A click on a spot is for this agent's window too, whatever window of the app is on top there.
place = re.search(r"TextArea.* @(\d+),(\d+),", a.tool("state", app="CuTextEdit", frames=True)[0]); spot = [int(place[1]) + 6, int(place[2]) + 8]
b.act("CuTextEdit", {"key": "cmd+down"}); o = a.act("CuTextEdit", {"click": spot}, {"type": "X"}); o2 = b.act("CuTextEdit", {"type": "Y"}); o3 = [x.act("CuTextEdit", {"key": "cmd+s"}) for x in (a, b)]; time.sleep(0.3)
check("X" in open(one).read().splitlines()[0] and open(two).read() == tb + "Y", "a click on a spot goes to its own window", (o, o2, o3, open(one).read(), open(two).read()))

# A window that another agent opens while this one waits is not this one's.
three = dir + "/three.txt"; open(three, "w").write("THREE\n")
together(lambda: a.act("CuTextEdit", {"key": "cmd+down"}, {"wait": 1500}, {"type": "mine"}, {"key": "cmd+s"}), lambda: (time.sleep(0.5), b.tool("open", app="CuTextEdit", file=three))); time.sleep(0.4)
check("mine" in open(one).read() and open(three).read() == "THREE\n", "typing after a wait does not go to a document another agent opened meanwhile", (open(one).read(), open(three).read()))
b.act("CuTextEdit", {"key": "cmd+w"}); b.tool("state", app="CuTextEdit", window="two.txt")

# Nor is one that comes by itself while it types, as when an app that was just started brings back its old windows.
four = dir + "/four.txt"; open(four, "w").write("FOUR\n"); words = [f"w{i} " for i in range(40)]
r, _ = together(lambda: a.act("CuTextEdit", {"click": area(sa)}, *[{"type": w} for w in words]), lambda: (time.sleep(0.5), subprocess.run(["open", "-g", "-a", ROOT + "/build/CuTextEdit.app", four])))
o = a.act("CuTextEdit", {"click": area(sa)}, {"type": "last"}, {"key": "cmd+s"}); time.sleep(0.4)
check("".join(words) + "last" in open(one).read() and "w" not in a.tool("state", app="CuTextEdit", window="four.txt")[0].split("TextArea", 1)[-1].splitlines()[0].split("=")[-1], "typing stays in its document when a window appears by itself", (r[0], o, open(one).read()))
a.act("CuTextEdit", {"window": "four.txt"}, {"key": "cmd+w"}); a.tool("state", app="CuTextEdit", window="one.txt")
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.5)  # opened from outside cu-core, it may have come to the front

# Three agents in different apps run in parallel; a slow wait of one does not hold up the others.
tim = {}
def timed(k, fn): t = time.time(); r = fn(); tim[k] = time.time() - t; return r
c.tool("state", app="CuFixture"); a.tool("open", app="Calculator")
(rc, rd, re_), total = together(
    lambda: timed("fixture", lambda: c.act("CuFixture", {"click": "Load Data"}, {"wait_for": "Loaded"}, {"set": "Full name", "value": "cy"}, {"click": "Search items"}, {"type": "parallel typing"})),
    lambda: timed("calc", lambda: a.act("Calculator", {"key": "escape"}, *[{"click": d} for d in "125"], {"click": "Multiply"}, {"click": "8"}, {"click": "Equals"})),
    lambda: timed("textedit", lambda: b.act("CuTextEdit", {"type": "more"})))
d = json.load(open(LOG))
check(d["name"] == "cy" and d["search"] == "parallel typing", "agent in the fixture was not disturbed", (rc, d["name"], d["search"]))
check("1,000" in rd[0] and tim["calc"] < 1.2, f"agent in Calculator got its answer in {tim['calc']:.2f} s while another waited {tim['fixture']:.2f} s", rd)
check("more" in re_[0], "agent in TextEdit typed meanwhile", re_)
check(front(a) == "Finder", "Finder stayed in front through all of it")

# Two agents typing in different apps at the same moment, repeatedly: nothing may cross over.
for i in range(5):
    together(lambda: c.act("CuFixture", {"set": "Full name", "value": ""}, {"click": "Full name"}, {"type": "x" * 60}), lambda: a.act("CuTextEdit", {"type": "y" * 60}), lambda: b.act("CuTextEdit", {"type": "z" * 60}))
d = json.load(open(LOG)); ta = a.tool("state", app="CuTextEdit", read=area(sa))[0]; tb = b.tool("state", app="CuTextEdit", read=area(sb))[0]
check(d["name"] == "x" * 60 and ta.count("y") == 300 and "z" not in ta and tb.count("z") == 300 and "y" not in tb, "typing in three windows at once never crosses over", (d["name"], ta[-80:], tb[-80:]))

# Foreground turns: exclusive, and the screen comes back.
(r1, r2), _ = together(lambda: c.act("CuFixture", {"click": "Load Data"}, {"wait": 500}, foreground=True), lambda: (time.sleep(0.3), a.act("Calculator", {"key": "escape"}, {"wait": 300}, foreground=True))[1])  # the second asks while the first is in front
time.sleep(0.5); check(not r1[1] and not r2[1] and front(a) == "Finder", "two foreground acts take turns, then Finder is back in front", (r1, r2, front(a)))

# Cancelling and leaving stop work at once.
c.send("tools/call", {"name": "act", "arguments": {"app": "CuFixture", "steps": [{"wait": 8000}, {"set": "Full name", "value": "too late"}]}}); time.sleep(0.4); t = time.time()
c.send("notifications/cancelled", {"requestId": c.n}, id=False); r = c.read()
check(r["isError"] and "stopped" in r["content"][0]["text"] and time.time() - t < 1, f"cancel stops a running act in {time.time() - t:.2f} s", r)
c.send("tools/call", {"name": "act", "arguments": {"app": "CuFixture", "steps": [{"wait": 1500}, {"set": "Full name", "value": "too late"}]}}); time.sleep(0.3)
c.f.close(); c.s.shutdown(socket.SHUT_RDWR); c.s.close(); time.sleep(2)
check(json.load(open(LOG))["name"] != "too late", "an agent that goes away does not keep acting")

p = subprocess.Popen([ROOT + "/build/cu", "act", "CuFixture", '[{"wait":1500},{"set":"Full name","value":"too late"}]'], env={**os.environ, "CU_SOCK": SOCK}); time.sleep(0.4); p.kill(); p.wait(); time.sleep(2)
r = subprocess.run([ROOT + "/build/cu", "act", "CuFixture", '[{"set":"Search items","value":"next"}]'], env={**os.environ, "CU_SOCK": SOCK}, capture_output=True, text=True)
d = json.load(open(LOG)); check(d["name"] != "too late" and d["search"] == "next", "nor does a `cu` command that is interrupted, and the next one works", (r, d["name"], d["search"]))

for agent in (a, b): agent.act("CuTextEdit", {"key": "cmd+s"}, {"wait": 200}, {"key": "cmd+w"})
a.tool("quit", app="Calculator"); subprocess.run(["pkill", "-x", "CuFixture"])
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
