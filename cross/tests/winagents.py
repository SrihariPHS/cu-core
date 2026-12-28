#!/usr/bin/env python3
"""Five agents at once on one Windows desktop, behind the user's window: each in an app of its own, and then all in one.
    py tests/winagents.py win_app.exe          (win_app.exe: see win_app.c; CU = path of cu.exe)"""
import json, os, shutil, subprocess, sys, tempfile, threading, time
from client import Agent, check, done
d = tempfile.mkdtemp(); names = ["alpha", "bravo", "cedar", "delta", "ember"]; apps = []; ROUNDS = 4
threading.Timer(150, lambda: (print("FAIL took too long", flush=True), os._exit(1))).start()
def app(name, *args):
    exe = os.path.join(d, name + ".exe"); shutil.copy(sys.argv[1], exe); path = os.path.join(d, name + ".json")
    apps.append(subprocess.Popen([exe, *args], env={**os.environ, "CU_APP_LOG": path, "CU_USER_LOG": path}))
def log(name):
    time.sleep(0.15)
    for _ in range(20):
        try: return json.load(open(os.path.join(d, name + ".json"), encoding="utf-8"))
        except (ValueError, OSError): time.sleep(0.05)
def together(jobs):
    ts = [threading.Thread(target=j) for j in jobs]; t = time.perf_counter(); [x.start() for x in ts]; [x.join() for x in ts]; return time.perf_counter() - t
for n in names: app(n)
time.sleep(3); app("person", "user"); time.sleep(2)
agents = [Agent() for _ in names]; wrong = []; began = log("person")["lost"]
[a.tool("state", app=n) for a, n in zip(agents, names)]

# Keys, a value, a choice, a drop-down and a menu: what one agent does must never reach the app of another.
def work(a, n, rounds=ROUNDS):
    for i in range(rounds):
        land, speed = ("Brazil", "Fast") if i % 2 == 0 else ("Australia", "Standard")
        o = a.act(n, {"click": "Notes"}, {"key": "ctrl+a"}, {"type": f"{n} typed {i}"}, {"set": "Name", "value": f"{n} {i}"}, {"set": "Country", "value": land}, {"set": "Quantity", "value": i + 1}, {"menu": "Format > Bold"})
        l = log(n); got = (l["notes"], l["name"], l["country"], l["qty"])
        if o[1] or got != (f"{n} typed {i}", f"{n} {i}", land, i + 1): wrong.append((n, i, o[0][:300], got))
alone = together([lambda: work(agents[0], names[0])]); check(not wrong, f"one agent alone ({ROUNDS * 7} steps in {alone:.1f} s)", wrong)
before = {n: log(n)["menus"] for n in names}; wrong.clear()
took = together([lambda a=a, n=n: work(a, n) for a, n in zip(agents, names)])
check(not wrong, f"five agents in five apps at the same time, and nothing mixed up ({5 * ROUNDS * 7} steps in {took:.1f} s)", wrong)
check(took < alone * 5 * 1.2, f"and they do not slow each other down ({took:.1f} s; {alone * 5:.1f} s one after another)")
print("     menu commands seen:", {n: (before[n], log(n)["menus"]) for n in names})

# In one app they take turns, and the steps of an act stay together.
wrong.clear()
def share(a, k):
    for i in range(3):
        text = f"agent {k} round {i}"
        o = a.act("alpha", {"set": "Name", "value": text}, {"click": "Notes"}, {"key": "ctrl+a"}, {"type": text}, {"expect": "Name", "value": text}, {"expect": "Notes", "value": text})
        if o[1]: wrong.append(o[0][:300])
took = together([lambda a=a, k=k: share(a, k) for k, a in enumerate(agents)])
check(not wrong, f"five agents in one app take turns ({took:.1f} s)", wrong)

early = log("person")["lost"]
# Two of the five want the front, for work of another kind, while the other three go on behind.
wrong.clear()
def mixed(a, n, front, i):
    for r in range(3):
        text = f"{n} mixed {r}"
        steps = [{"click": "Notes"}, {"key": "ctrl+a"}, {"type": text}, {"set": "Gift wrap", "value": r % 2 == 0}] if front else [{"set": "Name", "value": text}, {"set": "Country", "value": ("Brazil", "Japan", "Australia")[(r + i) % 3]}]
        o = a.act(n, *steps, foreground=front); l = log(n)
        if o[1] or (l["notes"] != text or l["gift"] != (r % 2 == 0) if front else l["name"] != text or l["country"] != ("Brazil", "Japan", "Australia")[(r + i) % 3]): wrong.append((n, r, "in front" if front else "behind", o[0][:300], l))
took = together([lambda a=a, n=n, i=i: mixed(a, n, i < 2, i) for i, (a, n) in enumerate(zip(agents, names))])
time.sleep(0.5); check(not wrong, f"two agents in front and three behind at the same time, each with work of its own ({took:.1f} s)", wrong)
check("[person] front" in agents[0].tool("apps")[0], "and the user has the front back after", agents[0].tool("apps")[0]); start = log("person")["lost"]

agents[1].p.kill(); agents[1].p.wait(); b = Agent(); o = b.act("bravo", {"set": "Name", "value": "after"}); check(not o[1] and log("bravo")["name"] == "after", "an agent that is killed blocks nobody", o)
u = log("person"); check(early == began and u["lost"] == start and "[person] front" in b.tool("apps")[0], "the user's window was in front all the time but for that", (began, early, start, u))
[a.close() for a in [agents[0], *agents[2:], b]]; [p.kill() for p in apps]
try: done()
except SystemExit as e: sys.stdout.flush(); os._exit(e.code)
