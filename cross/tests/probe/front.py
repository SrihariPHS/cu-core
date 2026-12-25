"""What goes wrong with a foreground act once devices are taken away: three agents, three apps, the user types all the while."""
import json, os, subprocess, sys, tempfile, threading, time
sys.path.insert(0, "/repo/cross/tests"); from client import Agent
here = "/repo/cross/tests"; d = tempfile.mkdtemp(); U = d + "/user.json"; names = ["Alpha", "Bravo", "Charlie"]; apps = []
for n in names: apps.append(subprocess.Popen([sys.executable, here + "/gtk3_app.py", n], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/{n}"}, stderr=subprocess.DEVNULL)); time.sleep(0.7)
apps.append(subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": U}, stderr=subprocess.DEVNULL)); time.sleep(1)
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip(); sh("wmctrl", "-a", "TheUser"); time.sleep(0.3); agents = [Agent() for _ in names]; go = [True]; typed = [0]
def user():
    while go[0]: sh("xdotool", "key", "u"); typed[0] += 1; time.sleep(0.05)
def read(p):
    for _ in range(50):
        try: return json.load(open(p))
        except (ValueError, OSError): time.sleep(0.01)
t = threading.Thread(target=user); t.start()
def round(steps, **k):
    o = {}; ts = [threading.Thread(target=lambda a=a, n=n: o.update({n: a.act(n, *steps(n), **k)})) for a, n in zip(agents, names)]; [x.start() for x in ts]; [x.join() for x in ts]; return o
bad = 0
for i in range(12):
    o = round(lambda n: ({"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"{n} {i}"}, {"key": "return"})); wrong = [n for n in names if o[n][1] or read(f"{d}/{n}")["search"] != f"{n} {i}"]
    if wrong: bad += 1; print("RESULT behind", i, wrong, [o[n][0][:300] for n in wrong], [read(f"{d}/{n}")["search"] for n in wrong], sh("xdotool", "getactivewindow", "getwindowname"))
go[0] = False; t.join(); time.sleep(0.3); have = len(read(U)["text"]); print(f"RESULT behind: {bad} of 12 rounds wrong; {have} of {typed[0]} of the user's letters arrived, the front was lost {read(U)['lost']}x")
bad = 0
for i in range(8):
    o = round(lambda n: ({"set": "Full name", "value": f"front {i}"}, {"wait": 150}), foreground=True); wrong = [n for n in names if o[n][1] or read(f"{d}/{n}")["name"] != f"front {i}"]; now = sh("xdotool", "getactivewindow", "getwindowname")
    if wrong or "TheUser" not in now: bad += 1; print("RESULT in front", i, wrong, [o[n][0][:300] for n in wrong], [read(f"{d}/{n}")["name"] for n in wrong], now)
print(f"RESULT in front: {bad} of 8 rounds wrong"); sys.stdout.flush(); [p.kill() for p in apps]; os._exit(0)
