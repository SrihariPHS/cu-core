#!/usr/bin/env python3
"""An agent's own pointer and keyboard come and go without harm: while they are there Chromium does not hear the user's keys, and GTK ends
if they go before it has read that they were over it.   cu --space -- python3 tests/devices.py"""
import json, os, signal, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = d + "/user.json"
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()
ours = lambda: sh("xinput", "list").count("cu ")
def until(ok, s=5):
    end = time.time() + s
    while time.time() < end and not ok(): time.sleep(0.05)
    return ok()
def app(kind, name): return subprocess.Popen([sys.executable, f"{here}/{kind}_app.py", name], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/{name}"}, stderr=subprocess.DEVNULL)
apps = {"gtk3": app("gtk3", "Alpha"), "gtk4": app("gtk4", "Bravo")}; user = subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": USER}, stderr=subprocess.DEVNULL)
# Side by side: what lies under another window never has our pointer over it for long.
def place(name, x): sh("wmctrl", "-r", name, "-e", f"0,{x},40,-1,-1")
time.sleep(2.5); place("TheUser", 1100); place("Alpha", 0); place("Bravo", 0); sh("wmctrl", "-a", "TheUser"); time.sleep(0.3); typing, typed = True, 0
def type_away():
    global typed
    while typing: sh("xdotool", "key", "u"); typed += 1; time.sleep(0.05)
t = threading.Thread(target=type_away); t.start()
steps = lambda i: ({"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"x {i}"})

a = Agent(); o = a.act("Alpha", *steps(0)); check(not o[1] and until(lambda: ours() == 0, 2), "an agent that rests has no pointer and keyboard", (o[0], sh("xinput", "list")))
o = a.act("Alpha", *steps(1)); check(not o[1], "the next act makes new ones", o[0]); a.close()

def ends(kind, times, stop):
    """Every act by a new agent, as a shell command is. `stop`: the app hangs when the agent goes, and hears of all of it later."""
    global apps
    dead = wrong = 0; p = apps[kind]
    for i in range(times):
        b = Agent(); wrong += b.act(str(p.pid), *steps(i))[1]
        if stop: p.send_signal(signal.SIGSTOP)
        b.close(); time.sleep(0.25)
        if stop: p.send_signal(signal.SIGCONT); time.sleep(0.2)
        if p.poll() is not None: dead += 1; p = apps[kind] = app(kind, f"Again{i}"); time.sleep(1.5)
    return dead, wrong
for kind in apps:
    for stop in (False, True): r = ends(kind, 8, stop); check(r == (0, 0), f"{kind}: 8 agents came and went{' while it hung' if stop else ''}, and it is still there", f"it ended {r[0]}x, {r[1]} acts failed")

p = apps["gtk4"]; a = Agent(); a.act(str(p.pid), *steps(9)); p.send_signal(signal.SIGSTOP); a.close(); time.sleep(1.5); had = ours(); front = sh("xdotool", "getactivewindow", "getwindowname"); p.send_signal(signal.SIGCONT)
check(had > 0 and until(lambda: ours() == 0) and p.poll() is None, "they stay as long as an app hangs, and go when it answers, also if the agent has left", (had, ours(), p.poll()))
check("TheUser" in front, "the user's window has the keyboard meanwhile", front)
a = Agent(); a.act(str(p.pid), *steps(10)); a.p.kill(); a.p.wait(); check(until(lambda: ours() == 0) and p.poll() is None, "an agent that is killed leaves none", (ours(), p.poll()))
typing = False; t.join(); time.sleep(0.3); text = json.load(open(USER))["text"]
check(text == "u" * typed, f"the user's {typed} keys all arrived", (typed, len(text))); [x.kill() for x in [*apps.values(), user]]; done()
