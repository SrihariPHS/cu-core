#!/usr/bin/env python3
"""Background check: drive apps that are NOT in front and confirm they stay behind.

    CU_SOCK=/tmp/cu-dev.sock python3 tests/background.py

Puts Finder in front, then works in Calculator and TextEdit behind it. Fails if any
step needed the app in front, or if the front app changed.
"""
import json, os, re, socket, subprocess, sys, time

SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/core.sock"))
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw"); n = 0

def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]
    return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000

def front():
    return tool("apps")[0].split(" [")[0] if False else next((l.split(" [")[0] for l in tool("apps")[0].splitlines() if l.endswith(" front")), "?")

def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond: sys.exit(1)

path = "/tmp/cu-bg.txt"; open(path, "w").write("alpha beta gamma\n")
subprocess.run(["pkill", "-x", "TextEdit"]); time.sleep(0.5)
tool("open", app="Calculator"); subprocess.run(["open", "-a", "TextEdit", path]); time.sleep(1.5)
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
check(front() == "Finder", "Finder is in front before the test")

st = tool("state", app="Calculator")[0]
import random
a, b = random.randint(11, 99), random.randint(2, 9)
steps = [{"key": "escape"}] + [{"click": d} for d in str(a)] + [{"click": "Multiply"}, {"click": str(b)}, {"click": "Equals"}]
out, err, ms = tool("act", app="Calculator", steps=steps)
check(not err and f'= "{a * b:,}"' in out, f"Calculator in background: {a}x{b} -> {a * b} ({ms:.0f} ms)")
check(front() == "Finder", "Finder still in front")

st = tool("state", app="TextEdit")[0]
area = re.search(r"^(e\d+) TextArea", st, re.M).group(1)
out, err, ms = tool("act", app="TextEdit", steps=[{"click": area}, {"key": "cmd+a"}, {"type": "typed in the background"}])
check(not err and "typed in the background" in out and "alpha" not in out.split("+ ")[-1] and "brought" not in out, f"TextEdit: select all + type replaces the text, no focus borrowed ({ms:.0f} ms)")
print("     " + out.splitlines()[-1][:160])
out, err, ms = tool("act", app="TextEdit", steps=[{"key": "cmd+s"}])
time.sleep(0.5)
check(open(path).read().startswith("typed in the background") and "brought" not in out, f"cmd+s saved the file, no focus borrowed ({ms:.0f} ms)")
print("     " + out.splitlines()[-1][:160])
check(front() == "Finder", "Finder still in front after typing and saving")

out, err, ms = tool("act", app="TextEdit", steps=[{"menu": "Edit > Select All"}])
check(not err and "selected" in out, f"menu Edit > Select All in background selects the text ({ms:.0f} ms)")
check(front() == "Finder", "Finder still in front after menus")

tool("quit", app="Calculator"); tool("act", app="TextEdit", steps=[{"key": "cmd+w"}], return_state=False)
time.sleep(0.5)
st = tool("state", app="TextEdit")[0]
if "Don't Save" in st or "Don’t Save" in st:
    tool("act", app="TextEdit", steps=[{"click": "Don't Save"}], return_state=False)
tool("quit", app="TextEdit")
os.remove(path)
print("all background checks passed")
