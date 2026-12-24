#!/usr/bin/env python3
"""System Save and Open panels, and work that goes back and forth between two windows. What counts is the file on disk, and that
the user's app stays in front all the while (it is looked at every 20 ms).

    sh tests/textedit.sh && CU_SOCK=~/.cu/dev.sock python3 tests/panels.py [rounds]

Documents are tested in a private copy of TextEdit, never next to real ones."""
import ctypes, glob, json, os, shutil, socket, subprocess, sys, tempfile, threading, time

SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock")); ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 6; failed = 0
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw")
DIR = tempfile.mkdtemp(prefix="cu-panels-test-", dir=os.path.expanduser("~")); APP = "CuTextEdit"
def tool(name, **args):
    f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def act(app, *steps, **k): return tool("act", app=app, steps=list(steps), **k)
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:1200]), flush=True); failed += not ok
def until(ok, seconds=2):
    end = time.time() + seconds
    while time.time() < end:
        if ok(): return True
        time.sleep(0.02)
    return False

class Front:
    """Who is in front, from the window server itself. `away`: for how many of the looks it was not the user's app."""
    sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"); services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    def now(self):
        psn, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int32(); self.sky._SLPSGetFrontProcess(psn); self.services.GetProcessPID(psn, ctypes.byref(pid)); return pid.value
    def __enter__(self):
        self.user, self.away, self.who, self.on = self.now(), 0, set(), True
        def look():
            while self.on:
                now = self.now(); time.sleep(0.02)
                if now != self.user: self.away += 1; self.who.add(subprocess.run(["ps", "-o", "comm=", "-p", str(now)], capture_output=True, text=True).stdout.strip().split("/")[-1])
        self.t = threading.Thread(target=look); self.t.start(); return self
    def __exit__(self, *_): self.on = False; self.t.join()

subprocess.run(["pkill", "-f", "CuTextEdit.app"]); time.sleep(0.4)
for left in glob.glob(os.path.expanduser("~/Library/Containers/dev.cu-core.textedit/Data/Library/Autosave Information/Unsaved CuTextEdit *")): os.remove(left)
subprocess.run(["open", "-g", "-F", "-a", os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/build/CuTextEdit.app"], check=True); time.sleep(1)
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
try:
    saved, opened, bad, ms = [], [], [], {"Save": [], "Open": []}
    with Front() as seen:
        for i in range(ROUNDS):
            name, words = f"{DIR}/letter {i}", f"only in letter {i}, {time.time():.3f}"
            o = [act(APP, {"key": "cmd+n"}, {"type": words}), act(APP, {"key": "cmd+s"}, {"wait_for": "Save As:"}), act(APP, {"set": "Save As:", "value": name}), act(APP, {"click": "Save"})]; ms["Save"].append(o[-1][2])
            saved.append(until(lambda: os.path.exists(name + ".rtf") and words in open(name + ".rtf").read()) and not any(x[1] for x in o) and "# sheet" not in tool("state", app=APP)[0])
            if not saved[-1]: bad.append([x[0][:260] for x in o])
            act(APP, {"key": "cmd+w"})
        for i in range(ROUNDS):
            # As models do it: the panel in one call, the path in the next, the button in a third; and all in one.
            steps = [{"key": "cmd+o"}, {"wait_for": "Open"}, {"key": "cmd+shift+g"}, {"type": f"{DIR}/letter {i}.rtf\n"}, {"click": "Open"}]
            o = [act(APP, *steps[:2]), act(APP, *steps[2:4]), act(APP, steps[4])] if i % 2 == 0 else [act(APP, *steps)]
            if i % 2 == 0: ms["Open"].append(o[-1][2])
            opened.append(not any(x[1] for x in o) and any("TextArea" in l and f"only in letter {i}," in l for l in tool("state", app=APP)[0].splitlines()))
            if not opened[-1]: bad.append([x[0][:260] for x in o] + [tool("state", app=APP)[0][:260]]); act(APP, {"key": "escape"}); act(APP, {"key": "escape"})
            else: act(APP, {"key": "cmd+w"})
    check(all(saved), f"save under a name in a folder, {sum(saved)} of {ROUNDS}, by what is in the file (Save: {', '.join(f'{x:.0f}' for x in ms['Save'])} ms)", bad)
    check(all(opened), f"open a file by its path, {sum(opened)} of {ROUNDS} (Open: {', '.join(f'{x:.0f}' for x in ms['Open'])} ms)", bad)
    check(seen.away == 0, f"the user's app stayed in front through all of it (away for {seen.away} looks)", seen.who)

    # The same name again: the panel asks, and the press does not count as done.
    open(DIR + "/taken.rtf", "w").write("old")
    act(APP, {"key": "cmd+n"}, {"type": "the new one"}, {"key": "cmd+s"}, {"set": "Save As:", "value": DIR + "/taken"}); o = act(APP, {"click": "Save"})
    check("Replace" in o[0] and open(DIR + "/taken.rtf").read() == "old", f"a name that is taken: the question shows, nothing is replaced yet ({o[2]:.0f} ms)", o)
    o = act(APP, {"wait_for": "No such text here"}); check(o[1] and "asks something first" in o[0] and o[2] < 4000, f"a wait that the question holds up says so ({o[2]:.0f} ms)", o)
    o = act(APP, {"click": "Replace"}); check(until(lambda: "the new one" in open(DIR + "/taken.rtf").read()), "and then replaced", o); act(APP, {"key": "cmd+w"})

    clip = subprocess.run(["pbpaste"], capture_output=True).stdout
    for front in (False, True):
        good, bad = 0, []
        for i in range(max(2, ROUNDS // 2)):
            one, two = f"{DIR}/from {front} {i}", f"{DIR}/into {front} {i}"; os.makedirs(one); os.makedirs(two); open(one + "/run.log", "w").close(); open(one + "/stay.txt", "w").close()
            tool("open", app="Finder", file=one); tool("open", app="Finder", file=two); time.sleep(0.3)
            o = act("Finder", {"window": os.path.basename(one)}, {"click": "run.log"}, {"key": "cmd+c"}, {"window": os.path.basename(two)}, {"key": "alt+cmd+v"}, **({"foreground": True} if front else {}))
            ok = until(lambda: os.path.exists(two + "/run.log") and not os.path.exists(one + "/run.log")) and os.path.exists(one + "/stay.txt"); good += ok
            if not ok: bad.append((o, os.listdir(one), os.listdir(two)))
            for w in (one, two): act("Finder", {"window": os.path.basename(w)}, {"key": "cmd+w"})
        check(not bad, f"a file moved from one window to another by keys, {'in front' if front else 'behind'}, {good} of {good + len(bad)}", bad)
    subprocess.run(["pbcopy"], input=clip)
finally:
    subprocess.run(["pkill", "-f", "CuTextEdit.app"]); shutil.rmtree(DIR)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
