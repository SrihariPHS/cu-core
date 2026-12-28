#!/usr/bin/env python3
"""What an agent does behind the window of somebody who types: does it work, and does the user notice? Judged by what the app and
the user's window heard. Needs build/CuFuzz.app (the user's window) and build/CuBehind.app.

    CU_SOCK=~/.cu/dev.sock python3 tests/behind.py
"""
import json, os, re, shutil, signal, socket, subprocess, sys, tempfile, time
from finder import remove_test_folder
from front import Front, Typist

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); failed = n = 0
s = socket.socket(socket.AF_UNIX); s.connect(os.path.expanduser(os.environ.get("CU_SOCK", "~/.cu/dev.sock"))); f = s.makefile("rw")
def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900]), flush=True); failed += not ok

D = tempfile.mkdtemp(prefix="cu-behind-", dir=os.path.expanduser("~")); LOG = D + "/log.json"; user = p = None
def start():
    app = subprocess.Popen([ROOT + "/build/CuBehind.app/Contents/MacOS/CuBehind"], env={**os.environ, "CU_BEHIND_LOG": LOG}); stop = time.time() + 10
    while not os.path.exists(LOG) and time.time() < stop: time.sleep(0.05)
    time.sleep(0.5); return app
heard = lambda: json.load(open(LOG))
def comes(what, want):
    """An app can take note of a choice only once its menu has faded out."""
    stop = time.time() + 1
    while heard()[what] != want and time.time() < stop: time.sleep(0.01)
    return heard()[what] == want
try:
    p = start(); user = Typist(ROOT + "/build/CuFuzz.app/Contents/MacOS/CuFuzz", D + "/user.json"); time.sleep(0.5)
    act = lambda *steps: tool("act", app=str(p.pid), steps=list(steps)); tool("state", app=str(p.pid)); front = Front()
    def unseen(what):
        """The user's window kept the front, and every letter typed meanwhile arrived in it."""
        lost = user.wrong(); check(not lost and not front.away and not user.stopped, what + ": the user goes on typing and keeps the front", (lost, front.away, front.who, user.stopped))
    with front:
        for a, b, place, want in (("Apples", "Cheese", "after", "Bread Cheese Apples Dates Eggs"), ("Eggs", "Bread", "before", "Eggs Bread Cheese Apples Dates"), ("Eggs", "Dates", "after", "Bread Cheese Apples Dates Eggs")):
            o = act({"drag": a, "to": b, "place": place}); check(comes("rows", want.split()) and not o[1], f"a row is put {place} another ({o[2]:.0f} ms)", (o, heard()))
    unseen("rows carried")
    with front:
        for want in ("Large", "Middle", "Small"): o = act({"set": "Size", "value": want}); check(comes("size", want) and not o[1], f"an option is chosen ({o[2]:.0f} ms)", (o, heard()))
    unseen("a drop-down")
    with front: o = act({"click": "Remark"}, {"wait": 150}, {"key": "cmd+a"}, {"type": "new words"})
    check(heard()["redraws"] == 1 and (heard()["box"] == "new words" and not o[1] or o[1] and heard()["box"] == "first words"), "a box that is made anew after the click gets the text, or it is said that it did not", (o, heard()))
    unseen("a box made anew")

    # The same number for another process is rare; what matters is that nothing known about an app outlives it.
    p.kill(); p.wait(); time.sleep(0.3); o = act({"click": "Remark"}); check(o[1], "an app that has quit is said to have", o)
    os.remove(LOG); p = start(); o = tool("act", app=str(p.pid), steps=[{"set": "Remark", "value": "after"}]); check(heard()["box"] == "after" and not o[1], "and one started anew works at once", (o, heard()))

    # A window comes up for a picture or two of the screen when it is clicked or opens a menu. It must not stay there, and a question that comes when
    # the click is long over must not bring it up for good either.
    def over(steps, wait):
        a = subprocess.Popen([ROOT + "/build/above", str(user.p.pid), str(p.pid)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); a.stdout.readline(); o = act(*steps); time.sleep(wait)
        return o, max([float(x) for x in a.communicate("\n")[0].split("\n") if re.fullmatch(r"[\d.]+", x)] or [0])
    for what, wait, *steps in (("a click at a place", 0.8, {"click": [247, 380]}), ("a box that is typed in", 0.8, {"click": "Remark"}, {"key": "cmd+a"}, {"type": "behind"}), ("a drop-down", 0.8, {"set": "Size", "value": "Large"}),
                               ("a question that comes late", 1.8, {"click": "Ask later"}), ("its answer", 0.8, {"click": "Keep"})):
        o, ms = over(steps, wait); check(not o[1] and ms < 150, f"{what}: the window does not stay over the user's (up for {ms:.0f} ms)", (o, ms))
    check(heard()["presses"] == 1 and heard()["answers"] == 1 and heard()["size"] == "Large", "and all of it was done", heard())

    os.mkdir(D + "/files"); os.mkdir(D + "/files/Box"); open(D + "/files/paper.txt", "w").write("x")
    with front: tool("open", app="Finder", file=D + "/files"); tool("act", app="Finder", steps=[{"key": "cmd+2"}, {"wait": 500}]); o = tool("act", app="Finder", steps=[{"drag": "paper.txt", "to": "Box"}])
    stop = time.time() + 2
    while not os.path.exists(D + "/files/Box/paper.txt") and time.time() < stop: time.sleep(0.05)
    check(os.path.exists(D + "/files/Box/paper.txt") and not o[1], f"a file is carried into a folder ({o[2]:.0f} ms)", o); unseen("a file carried"); tool("act", app="Finder", steps=[{"key": "cmd+w"}])
finally:
    if user: user.stop()
    if p: p.kill()
    remove_test_folder(D)
print("all passed" if not failed else f"{failed} failed"); sys.exit(bool(failed))
