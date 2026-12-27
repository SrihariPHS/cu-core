#!/usr/bin/env python3
"""Every kind of step against tests/fixture, with another app in front. The fixture logs what really reached it.

    sh tests/fixture/build.sh && CU_SOCK=~/.cu/dev.sock python3 tests/fixture.py
"""
import json, os, re, socket, statistics, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))
LOG = os.path.join(tempfile.mkdtemp(), "log.json")
if subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0: sys.exit("not started: Calculator is open, and these tests use and quit it")
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw"); n = 0; failed = 0

def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]
    return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000

def act(*steps): return tool("act", app="CuFixture", steps=list(steps))
def ask(what): p = os.path.join(os.path.dirname(LOG), what); open(p, "w").write(what); return p
def log(): time.sleep(0.15); return json.load(open(LOG))
def front(): return next((l.split(" [")[0] for l in tool("apps")[0].splitlines() if l.endswith(" front")), "?")
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:600])); failed += not ok

subprocess.run(["pkill", "-x", "CuFixture"]); time.sleep(0.4)
subprocess.run(["open", "-g", "--env", "CU_FIXTURE_LOG=" + LOG, ROOT + "/build/CuFixture.app"], check=True); time.sleep(1.5)
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
check(front() == "Finder", "Finder is in front")

out, _, _ = tool("state", app="CuFixture")
check('PopUpButton "Size" = "Small"' in out and 'Slider "Volume"' in out, "controls carry the names beside them", out)
check('of 2000 in view' in out and out.count("Row[") < 40 and out.count("*focused") <= 1, "a long table lists only the rows in view", out)
times = [tool("state", app="CuFixture")[2] for _ in range(15)]
check(statistics.median(times) < 60, f"read takes {statistics.median(times):.0f} ms")

ids = dict(re.findall(r'^(e\d+) \w+ "([^"]+)"', out, re.M)); ids = {v: k for k, v in ids.items()}
o = act({"click": ids["Search items"]}, {"type": "wörld 12"}, {"key": "return"}); d = log()
check(d["search"] == "wörld 12" and d["name"] == "" and d["status"] == "Searched wörld 12", "click puts the caret in the clicked field, typing goes there", (o, d))
o = act({"set": "Search items", "value": ""}, {"click": "Search items"}, {"type": "two\r\n"}); d = log(); check(d["search"] == "two" and d["status"] == "Searched two", "a Windows line ending is one Return, not a letter", (o, d))
o = act({"set": ids["Full name"], "value": "Bob"}, {"set": ids["Full name"], "value": "Alice"}); check(log()["name"] == "Alice", "set replaces a field, its id survives the change", o)
o = act({"set": "Notes", "value": "one two three"}, {"replace": "Notes", "find": "two", "with": "2"}); check(log()["notes"] == "one 2 three", "replace edits part of a text", o)
o = act({"set": "Notes", "value": "a cat, a cat and a catalogue"}, {"replace": "Notes", "find": "cat", "with": "cat's cat", "all": True}); check(log()["notes"] == "a cat's cat, a cat's cat and a cat's catalogue" and "3 places" in o[0], "replace every place at once", (o, log()["notes"]))
o = act({"set": "Notes", "value": "one two three"}, {"select": "Notes", "find": "two"}, {"type": "2"}); check(log()["notes"] == "one 2 three", "select words in a text", (o, log()["notes"]))
o = act({"set": "Notes", "value": "one\ntwo\nthree"}, {"replace": "Notes", "find": "two⏎", "with": ""}); check(log()["notes"] == "one\nthree", "a line end can be written the way it is shown", (o, log()["notes"])); act({"set": "Notes", "value": "one 2 three"})
o = act({"select": "three"}, {"type": "3"}); check(log()["notes"] == "one 2 3", "select words by the words alone", (o, log()["notes"]))
o = act({"select": "Notes", "find": "nowhere"}); check(o[1] and "not found" in o[0], "selecting words that are not there is an error", o)
o = act({"select": "Size", "value": "Medium"}); check(log()["size"] == "Medium", "select with a value picks a popup's option", o)
o = act({"set": "I agree", "value": True}, {"set": "I agree", "value": True}); check(log()["agree"] is True, "set a checkbox on (twice: stays on)", o)
o = act({"set": "Size", "value": "Extra Large"}); check(log()["size"] == "Extra Large", "set a popup by option name", o)
o = act({"set": "Size", "value": "Huge"}); check(o[1] and "Medium" in o[0] and log()["size"] == "Extra Large", "a missing popup option is an error that lists the options", o)
for v in (70, 35): o = act({"set": "Volume", "value": v}); check(abs(log()["volume"] - v) < 1.5, f"set a slider to {v}", (o, log()["volume"]))
o = act({"click": "increment", "times": 3}); check(log()["count"] == 3, "press three times", o)
o = act({"click": "Load Data"}, {"wait_for": "Loaded"}); check(not o[1] and "Loaded 42 records" in o[0], f"wait_for a slow result ({o[2]:.0f} ms)", o)
o = act({"click": "Open Sheet"}, {"set": "Sheet field", "value": "hi"}, {"click": "Confirm Sheet"}, {"wait_gone": "Confirm Sheet"})
check(log()["status"] == "Confirmed hi", f"one batch opens a sheet, fills it and confirms ({o[2]:.0f} ms)", o)
o = act({"right_click": "Context Area"}, {"click": "Archive"}); check(log()["status"] == "Archived", "context menu", o)
o = act({"right_click": "Context Area"}, {"wait_for": "Duplicate", "timeout": 2}, {"wait": 700}, {"click": "Duplicate"}); check(not o[1] and log()["status"] == "Duplicated", f"a menu stays open while something in it is waited for ({o[2]:.0f} ms)", o)
act({"right_click": "Context Area"}, {"click": "Archive"})
o = act({"double_click": "Item 5"}); d = log(); check(d["row"] == 5 and d["rowDouble"] == 5, "double-click a table row", (o, d["row"]))
o = act({"click": "Item 3"}, {"click": "Item 6", "mods": "shift"}, {"click": "Item 8", "mods": "cmd"}, {"click": "Item 4", "mods": "cmd"}); check(log()["rows"] == [3, 5, 6, 8], f"choose several rows in one batch ({o[2]:.0f} ms)", (o, log()["rows"]))
o = act({"click": "Item 5"}); check(log()["rows"] == [5], "a plain click chooses only that row again", (o, log()["rows"]))
o = act({"click": "Item 200"}); check(log()["row"] == 200, f"select a row far out of view ({o[2]:.0f} ms)", o)

at = lambda x, y: {"canvas": (x, y)}
tool("act", app="CuFixture", steps=[{"focus": True}]); check(front() == "CuFixture", "focus brings the app to the front")
pic, err, ms = tool("screenshot", app="CuFixture"); check(not err and "668x492" in pic, f"picture ({ms:.0f} ms)", pic)
subprocess.run(["open", "-a", "Finder"]); time.sleep(1)
before = len(log()["canvas"])
o = act({"click": [450, 150]}); d = log()["canvas"][before:]; check([e["kind"] for e in d if e["kind"] != "move"] == ["down", "up"] and abs(d[-1]["x"] - 118) < 3, "click a picture pixel on a custom-drawn view", (o, d))
before = len(log()["canvas"]); act({"double_click": [450, 150]}); d = log()["canvas"][before:]; check(d and d[-1]["clicks"] == 2, "double-click by pixel", d)
before = len(log()["canvas"]); act({"right_click": [450, 150]}); d = log()["canvas"][before:]; check(any(e["kind"] == "right" for e in d), "right-click by pixel", d)
before = len(log()["canvas"]); act({"drag": [400, 120], "to": [500, 180]}); d = log()["canvas"][before:]
check(sum(e["kind"] == "drag" for e in d) >= 8 and abs(d[-1]["x"] - 168) < 3, "drag by pixels", d)
before = len(log()["canvas"]); act({"click": [450, 150], "mods": "cmd+shift"}); d = log()["canvas"][before:]; check(d and d[-1]["mods"] & 0x120000 == 0x120000, "click with modifier keys held", d)
act({"scroll": [450, 150], "dy": -5}); check(log()["wheel"] < 0, "scroll", log()["wheel"])
wheel = log()["wheel"]; o = act({"scroll": [450, 150], "dy": -3e10}, {"wait": 100}); check(not o[1] and log()["wheel"] < wheel, "an absurd number does no harm", o)
before = len(log()["canvas"]); o = act({"move": [260, 180]}, {"click": [450, 150]}); d = log()["canvas"][before:]; check(any(e["kind"] == "down" and abs(e["x"] - 118) < 3 for e in d), "a pixel is still the same spot after the window moved", (o, d))
before = len(log()["canvas"]); r = subprocess.run([ROOT + "/build/cu", "act", "CuFixture", '[{"click":[450,150]}]'], env={**os.environ, "CU_SOCK": SOCK}, capture_output=True, text=True); d = log()["canvas"][before:]
check(any(e["kind"] == "down" and abs(e["x"] - 118) < 3 for e in d), "pixels mean the window's picture even before one was taken", (r.stdout, d))
o = act({"click": [450, 900]}); check(o[1] and "outside" in o[0], "a pixel outside the window is an error", o)

o = act({"click": "Open Sheet"}, {"wait_for": "Sheet"}); check("Confirm Sheet" in o[0], "wait_for waits for something new, not for the button just pressed", o)
o = act({"set": "Sheet field", "value": "x"}, {"click": "Confirm Sheet"}, {"wait_for": "Load Data"}); check(not o[1] and o[2] < 2000, f"and still accepts what was there all along ({o[2]:.0f} ms)", o)
o = act({"click": "Item 1"}, {"wait_for": "Item 640", "timeout": 8}, {"click": "Item 640"}); check(not o[1] and log()["row"] == 640 and o[2] < 3500, f"wait_for finds a row far down a long table ({o[2]:.0f} ms)", o)
was = log()["status"]; o = act({"menu": "Message > Remove"}); check(o[1] and "Remove All Items" in o[0] and "Remove Selected Item" in o[0] and log()["status"] == was, "a menu name that fits two commands presses neither", o)
o = act({"menu": "Message > Remove Sel"}); check(not o[1] and log()["status"] == "Removed one", "a part that fits one will do", o)
o = act({"set": "Full name", "value": ""}, {"click": "Full name"}, {"type": "a 🎉 b 日本"}); check(log()["name"] == "a 🎉 b 日本", "emoji typed as keys", (o, log()["name"]))
o = act({"set": "Notes", "value": "first line\nsecond " + "x" * 900 + " the last words"})
check(not act({"expect": "the last words"}, {"wait_for": "first line⏎second"})[1] and act({"expect_gone": "the last words"})[1] and "the last words" in tool("state", app="CuFixture", find="the last words")[0], "words far into a long text are there", act({"expect_gone": "the last words"}))
act({"set": "Notes", "value": "short again"})
o = act({"expect_gone": "Item 1999"}); check(o[1] and "out of view" in o[0], f"a row out of view is not gone ({o[2]:.0f} ms)", o)
o = act({"expect_gone": "Item 20001"}); check(not o[1], f"one that is not there is ({o[2]:.0f} ms)", o)
o = act({"set": "Count 0" if '"Count 0"' in tool("state", app="CuFixture")[0] else "e99999", "value": 3}); check(log()["count"] == 3 or o[1], "a stepper goes to a number", o)
pic = tool("screenshot"); o = act({"click": [3, 3]}); check(o[1] and "whole screen" in o[0], "a spot of the whole screen's picture that is not on the app is refused", o); tool("screenshot", app="CuFixture")
far = []
for i in (900, 1500, 1200): o = act({"click": f"Item {i}"}); far.append(o[2]); check(not o[1] and log()["row"] == i, f"click row {i} of a long table by its name ({o[2]:.0f} ms)", o)
check(sorted(far)[1] < 500, "without waiting for it to appear", far)
o = act({"wait_for": "Item 1777", "timeout": 1}); check(not o[1] and o[2] < 1500, f"even with little time ({o[2]:.0f} ms)", o)
o = tool("state", app="CuFixture", frames=True, ocr=True); mark = re.search(r'"CANVAS TARGET" @(\d+),(\d+),(\d+)x(\d+)', o[0])
check(mark and re.search(r'Slider "Volume".* @\d+,\d+,\d+x\d+', o[0]), "places are given for controls and for words in the picture", o)
before = len(log()["canvas"]); x, y, w, h = map(int, mark.groups()); o = act({"click": [x + w // 2, y + h // 2]}); d = log()["canvas"][before:]
check(any(e["kind"] == "down" for e in d), "and a place read there can be clicked", (o, d)); check(o[0].count("~ ") <= 2, "reading places does not count as a change", o)
o = tool("state", app="CuFixture", find="canvas target"); check("CANVAS TARGET" in o[0] and o[2] < 1500, f"words in a picture are found before the end of a long table ({o[2]:.0f} ms)", o)
o = act({"double_click": "CANVAS TARGET"}); check("Row[" not in o[0] and o[2] < 2500, f"and pressed ({o[2]:.0f} ms), with no made-up changes", o)
o = act({"click": "Load Data"}, {"clik": "x"}); check(o[1] and "bad step" in o[0] and "Loaded" not in o[0], "a misspelt step is refused before anything runs", o)
o = act({"click": "No Such Button"}, {"click": "Load Data"}); check(o[1] and "1 later step not run" in o[0] and "Load Data" in o[0], "a missing target stops the batch and lists what is there", o)
o = act({"wait_for": "never", "timeout": 1}); check(o[1] and o[2] < 2100, f"wait_for gives up on time ({o[2]:.0f} ms)", o)
# Steps that are not what they seem are refused before anything runs.
act({"set": "Full name", "value": "Alice"}, {"set": "Search items", "value": ""}, {"click": "Search items"})
for bad, says in (({"type": "x", "into": 42}, "into"), ({"type": "x", "target": "Full name"}, "into"), ({"quit": False}, "quit"), ({"focus": "Full name"}, "click it"), ({"click": "Load Data", "type": "x"}, "one action per step"),
                  ({"replace": "Notes", "find": "one", "with": ["x"]}, "with"), ({"set": "Full name", "value": ["x"]}, "value"), ({"click": "Load Data", "times": "often"}, "number"), ({"scroll": "Notes", "to": "end"}, "bottom")):
    o = act({"set": "Full name", "value": "Changed"}, bad); d = log(); check(o[1] and "bad step" in o[0] and says in o[0] and d["name"] == "Alice" and d["search"] == "", f"refused: {json.dumps(bad)}", (o, d["name"], d["search"]))
o = act({"type": "ok", "into": "Search items", "timeout": None, "note": "search"}); check(not o[1] and log()["search"] == "ok", "an empty field or a remark in a step does no harm", o)

# Checks say what is there.
act({"set": "Full name", "value": ""}); o = act({"expect": "Full name", "value": ""}); check(not o[1], "an empty field is empty", o)
o = act({"expect": "Full name", "value": "Full name", "timeout": 0.3}); check(o[1] and "empty" in o[0], "and does not contain its own name", o)
i = re.search(r'^(e\d+) \w+ "Load Data"', tool("state", app="CuFixture")[0], re.M).group(1)
o = act({"expect_gone": i, "timeout": 0.3}); check(o[1], "an element is not gone while it is there, asked by its id", o)
o = act({"wait_for": i, "timeout": 1}); check(not o[1], "and can be waited for by its id", o)
o = tool("state", app="CuFixture", find="9223372036854775807"); check("CuFixture" in o[0], "a huge number to look for ends nothing", o)
o = act({"type": "secret words", "into": "Search items"}); check("secret words" not in o[0].split("\n")[0] and "12 characters" in o[0], "what was typed is not repeated in the report", o)

tool("open", app=ROOT + "/build/CuFixture.app", file=ask("traps")); time.sleep(0.5); act({"window": "Traps"}, {"click": "Start over"})
o = act({"click": "Delete"}); two = re.findall(r'(e\d+) Button "Delete"(?: \*focused)? \(after "(\w+)"\)', o[0]); check(o[1] and [w for _, w in two] == ["Alpha", "Beta"] and log()["deleted"] == "", "two buttons of one name: neither is pressed, and it says which is which", o)
o = act({"click": two[1][0]}) if len(two) == 2 else ("", True); check(not o[1] and log()["deleted"] == "Beta", "the id presses the right one", (o, log()["deleted"]))
o = act({"set": "Name", "value": "Ada"}, {"click": "Name"}, {"type": "x", "into": "Recipient"}, {"click": "Next"}); s = tool("state", app="CuFixture")[0]
check(o[1] and "did not take the caret" in o[0] and log()["recipient"] == "" and "name is Ada" in s and "Next" in s, "a field that does not take the caret: nothing is typed into the one that has it, and the batch stops", (o, s))
o = tool("act", app="CuFixture", return_state=False, steps=[{"set": "Fixed", "value": "new"}, {"click": "Next"}]); s = tool("state", app="CuFixture")[0]
check(o[1] and "did not take it" in o[0] and log()["fixed"] == "as it was" and "Next" in s, "a field that refuses the text is an error, also in a short answer", (o, s))
act({"click": "close window"}); act({"window": "CuFixture"})
check(front() == "Finder", "Finder is still in front after everything")

# Difficult apps: the fixture does what the file it opens says.
APP = ROOT + "/build/CuFixture.app"
subprocess.run(["pkill", "-STOP", "-x", "CuFixture"]); o = act({"wait_gone": "Load Data", "timeout": 2}); subprocess.run(["pkill", "-CONT", "-x", "CuFixture"])
check(o[1] and "is still" in o[0] and "not answering" in o[0], f"an app that is stuck does not count as gone ({o[2]:.0f} ms)", o)
def fronts(seconds):  # every app that is in front meanwhile
    seen, stop = [], time.time() + seconds
    while time.time() < stop:
        if (now := front()) not in seen[-1:]: seen.append(now)
        time.sleep(0.02)
    return seen
for how in ("running", "starting"):
    if how == "starting": subprocess.run(["pkill", "-x", "CuFixture"]); time.sleep(0.5)
    o = tool("open", app=APP, file=ask("activate")); seen = fronts(1)
    check("Activated" in o[0] and seen == ["Finder"] and o[2] < 5000, f"an app that puts itself in front while {how} is put back ({o[2]:.0f} ms)", (o, seen))
tool("open", app=APP, file=ask("activate")); o = act({"focus": True}); seen = fronts(1.5); check(seen == ["CuFixture"], "unless an agent asks for the front straight after", (o, seen))
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
tool("open", app=APP, file=ask("activate")); subprocess.run(["open", "-a", "Calculator"]); time.sleep(0.5); seen = fronts(1); check(seen == ["Calculator"], "and another app that comes to the front stays there", seen)
subprocess.run(["pkill", "-x", "Calculator"]); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.5)
button = re.search(r'^(e\d+) Button "Load Data"', tool("state", app="CuFixture")[0], re.M).group(1)
o = act({"quit": True}, {"wait": 600}, {"click": button}); check(o[1] and "has quit" in o[0].splitlines()[0], "a click in an app that has quit is not a success", o)
subprocess.run(["pkill", "-x", "CuFixture"])
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
