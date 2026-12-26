#!/usr/bin/env python3
"""Agents that only look come and go while the user types in an app of GTK 3 that no agent touches. Such an app ends if the last user of its
accessibility goes while it handles a key.   cu --space -- python3 tests/leave.py"""
import json, os, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = d + "/user.json"
helpers = lambda: subprocess.run(["pgrep", "-fc", "--", "--tidy-after"], capture_output=True, text=True).stdout.strip()
other = subprocess.Popen([sys.executable, here + "/gtk3_app.py", "Alpha"], env={**os.environ, "CU_FIXTURE_LOG": d + "/alpha"}, stderr=subprocess.DEVNULL); time.sleep(1)
def start():
    global user
    user = subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": USER}, stderr=subprocess.DEVNULL); time.sleep(1.5)
    subprocess.run(["wmctrl", "-a", "TheUser"]); time.sleep(0.2)
start(); typing = True
def type_away():
    while typing: subprocess.run(["xdotool", "type", "--delay", "15", "u" * 50])
t = threading.Thread(target=type_away, daemon=True); t.start()
for pause in (0, 0.25):  # one right after the other, and with time for the helper to go in between
    n, ended, failed, end = 0, [], 0, time.time() + 20
    while time.time() < end:
        a = Agent(); failed += a.act("Alpha", {"wait_for": "Search items"})[1]; a.close(); n += 1; time.sleep(pause)
        if user.poll() is not None: ended.append(user.poll()); start()
    check(not ended and not failed, f"{n} agents came and went, {pause} s apart, and the app the user types in is still there", (ended, failed))
typing = False; t.join(); end = time.time() + 8
while helpers() != "0" and time.time() < end: time.sleep(0.05)
check(helpers() == "0", "no helper is left behind when the user rests", helpers())
other.kill(); user.kill(); done()
