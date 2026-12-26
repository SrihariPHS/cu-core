#!/usr/bin/env python3
"""Several agents at once on one desktop, while the user types.   cu --space -- python3 tests/agents.py"""
import json, os, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = d + "/user.json"
names = ["Alpha", "Bravo", "Charlie", "Delta"]; apps = []
for n in names: apps.append(subprocess.Popen([sys.executable, here + "/gtk3_app.py", n], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/{n}"}, stderr=subprocess.DEVNULL)); time.sleep(0.7)
apps.append(subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": USER}, stderr=subprocess.DEVNULL)); time.sleep(1)
def read(p):
    for _ in range(50):
        try: return json.load(open(p))
        except (ValueError, FileNotFoundError): time.sleep(0.01)
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()
sh("wmctrl", "-a", "TheUser"); time.sleep(0.3)
typing, typed = True, 0
def type_away():
    global typed
    while typing: sh("xdotool", "key", "u"); typed += 1; time.sleep(0.05)
user = threading.Thread(target=type_away, daemon=True); user.start()

def together(jobs):
    ts = [threading.Thread(target=j) for j in jobs]; t = time.time(); [x.start() for x in ts]; [x.join() for x in ts]; return time.time() - t

# Real keys and real clicks, not only accessibility: this is where agents would step on each other.
agents = [Agent() for _ in names]; wrong = []
def work(a, n):
    for i in range(6):
        text = f"{n} {i}"
        o = a.act(n, {"click": "Search items"}, {"key": "ctrl+a"}, {"type": text}, {"key": "return"}, {"click": [500, 100]}, {"expect": f"Searched {text}"})
        if o[1] or read(f"{d}/{n}")["search"] != text: wrong.append((n, i, o[0][:300], read(f"{d}/{n}")["search"]))
took = together([lambda a=a, n=n: work(a, n) for a, n in zip(agents, names)])
check(not wrong, f"4 agents typed and clicked in 4 apps at the same time (24 acts in {took:.1f} s)", wrong)
check(all(len([e for e in read(f"{d}/{n}")["canvas"] if e["kind"] == "down"]) == 6 for n in names), "every click landed in its own app", [len(read(f"{d}/{n}")["canvas"]) for n in names])

# One app shared by all: acts take turns, whole batches stay together.
wrong = []
def share(a, k):
    for i in range(5):
        text = f"agent {k} round {i} " * 3
        o = a.act("Alpha", {"set": "Full name", "value": text}, {"click": "Search items"}, {"key": "ctrl+a"}, {"type": text}, {"expect": "Full name", "value": text}, {"expect": "Search items", "value": text})
        if o[1]: wrong.append(o[0][:300])
took = together([lambda a=a, k=k: share(a, k) for k, a in enumerate(agents)])
check(not wrong, f"4 agents shared one app without mixing their text (20 acts in {took:.1f} s)", wrong)

typing = False; user.join(); time.sleep(0.2)
check(read(USER)["text"] == "u" * typed, f"the user's {typed} keys all arrived", (typed, read(USER)["text"]))
wrong = []
for i in range(6):
    together([lambda a=a, n=n: a.act(n, {"set": "Full name", "value": f"front {i}"}, {"wait": 150}, foreground=True) for a, n in zip(agents[:3], names)]); now = sh("xdotool", "getactivewindow", "getwindowname")
    if "TheUser" not in now or any(read(f"{d}/{n}")["name"] != f"front {i}" for n in names[:3]): wrong.append((i, now))
check(not wrong, "3 agents that all want the front take turns, and the user's window is back after", wrong)
agents[0].p.kill(); agents[0].p.wait(); b = Agent(); o = b.act("Alpha", {"click": "Search items"}, {"key": "ctrl+a"}, {"type": "after"}, {"expect": "Search items", "value": "after"})
check(not o[1] and f"cu {agents[0].p.pid} " not in sh("xinput", "list"), "an agent that is killed blocks nobody and its pointer is cleaned up", (o, sh("xinput", "list")))
c = Agent()
for steps in ([{"wait": 1000}], [{"set": "Full name", "value": "too late"}]): c.send("tools/call", name="act", arguments={"app": "Bravo", "steps": steps})
time.sleep(0.3); c.p.stdin.close(); c.p.wait(5); time.sleep(0.3); check(read(f"{d}/Bravo")["name"] != "too late", "a call still waiting when its agent leaves is not begun", read(f"{d}/Bravo")["name"])
[a.close() for a in agents[1:] + [b]]; [p.kill() for p in apps]; done()
