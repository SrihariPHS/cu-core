#!/usr/bin/env python3
"""Every kind of step on a GTK app that a user's window covers, while that user types. The app and the user's window
log what really reached them.   cu --space -- python3 tests/gtk.py [gtk4]"""
import json, os, re, signal, statistics, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp()
LOG, USER = d + "/app.json", d + "/user.json"
env = {**os.environ, "CU_FIXTURE_LOG": LOG, "CU_USER_LOG": USER}
kit = sys.argv[1] if len(sys.argv) > 1 else "gtk3"; four = kit == "gtk4"
app = subprocess.Popen([sys.executable, f"{here}/{kit}_app.py"], env=env, stderr=subprocess.DEVNULL); time.sleep(1.5)
person = subprocess.Popen([sys.executable, here + "/user_app.py"], env=env, stderr=subprocess.DEVNULL); time.sleep(1.2)
def read(p):
    for _ in range(50):
        try: return json.load(open(p))
        except (ValueError, FileNotFoundError): time.sleep(0.01)
def log(): time.sleep(0.1); return read(LOG)
def user(): return read(USER)
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()

typing = False; a = Agent()
def act(*s, **k):
    before = user(); r = a.act("CuFixture", *s, **k); after = user()
    if typing and (after["lost"], after["clicks"]) != (before["lost"], before["clicks"]) and "Open Sheet" not in str(s): print("     disturbed the user:", s, before["lost"], "->", after["lost"], "clicks", after["clicks"])
    if typing and "TheUser" not in sh("xdotool", "getactivewindow", "getwindowname"): print("     active window is wrong after", s, sh("xprop", "-root", "_NET_ACTIVE_WINDOW"))
    return r
# The windows of both programs may still be on their way, and the last one to come gets the front.
for _ in range(20):
    sh("wmctrl", "-a", "TheUser"); time.sleep(0.3)
    if all("TheUser" in (sh("xdotool", "getactivewindow", "getwindowname"), time.sleep(0.2))[0] for _ in range(3)): break
check("TheUser" in next((l for l in a.tool("apps")[0].splitlines() if l.endswith(" front")), ""), "the user's window is in front", a.tool("apps"))
sh("xdotool", "mousemove", "700", "500"); lost = user()["lost"]
typing = True; typed = 0
def type_away():
    global typed
    while typing: sh("xdotool", "key", "x"); typed += 1; time.sleep(0.04)
t = threading.Thread(target=type_away, daemon=True); t.start()

out, _, _ = a.tool("state", app="CuFixture")
check('PopUpButton "Size" = "Small"' in out and 'Slider "Volume"' in out and 'TextField "Full name"' in out, "controls carry the names beside them", out)
check((four or "of 2000" in out) and 5 < out.count("Row[") < 40 and "# columns: c1 Name | c2 Value" in out, "a long table lists only the rows in view", out)
times = [a.tool("state", app="CuFixture")[2] for _ in range(20)]; check(statistics.median(times) < 40, f"read takes {statistics.median(times):.0f} ms", times)

o = act({"click": "Search items"}, {"type": "wörld 12"}, {"key": "return"}); l = log()
check(l["search"] == "wörld 12" and l["name"] == "" and l["status"] == "Searched wörld 12", "click puts the caret in the clicked field, typing goes there", (o, l))
o = act({"set": "Full name", "value": "Bob"}, {"set": "Full name", "value": "Alice"}); check(log()["name"] == "Alice", "set replaces a field", o)
o = act({"set": "Notes", "value": "one two three"}, {"replace": "Notes", "find": "two", "with": "2é"}); check(log()["notes"] == "one 2é three", "replace edits part of a text", (o, log()["notes"]))
o = act({"replace": "three", "with": "four"}); check(log()["notes"] == "one 2é four", "replace finds the field by the text", (o, log()["notes"]))
o = act({"set": "Notes", "value": "a cat, a cat and a catalogue"}, {"replace": "Notes", "find": "cat", "with": "cat's cat", "all": True}); check(log()["notes"] == "a cat's cat, a cat's cat and a cat's catalogue" and "3 places" in o[0], "replace every place at once", (o, log()["notes"]))
o = act({"set": "Notes", "value": "één two three"}, {"select": "Notes", "find": "two"}, {"type": "2"}); check(log()["notes"] == "één 2 three", "select words in a text", (o, log()["notes"]))
o = act({"click": "Notes"}, {"key": "ctrl+a"}, {"key": "delete"}, {"type": "日本 ok\nline 2 😀"}); check(log()["notes"] == "日本 ok\nline 2 😀", "typing any language, several lines", (o, log()["notes"]))
o = act({"set": "I agree", "value": True}, {"set": "I agree", "value": True}); check(log()["agree"] is True, "set a checkbox on (twice: stays on)", o)
o = act({"set": "Size", "value": "Extra Large"}); check(log()["size"] == "Extra Large", f"set a drop-down by option name ({o[2]:.0f} ms)", o)
o = act({"set": "Size", "value": "Huge"}); check(o[1] and "Medium" in o[0] and log()["size"] == "Extra Large", "a missing option is an error that lists the options", o)
for v in (70, 35): o = act({"set": "Volume", "value": v}); check(abs(log()["volume"] - v) < 1.5, f"set a slider to {v}", (o, log()["volume"]))
o = act({"set": "Count", "value": 3}); check(log()["count"] == 3, "set a number field", o)
o = act({"click": "Load Data"}, {"wait_for": "Loaded"}); check(not o[1] and "Loaded 42 records" in o[0], f"wait_for a slow result ({o[2]:.0f} ms)", o)
o = act({"click": "Open Sheet"}, {"set": "Sheet field", "value": "hi"}, {"click": "Confirm Sheet"}, {"wait_gone": "Confirm Sheet"}); check(log()["status"] == "Confirmed hi", f"one batch opens a dialog, fills it and confirms ({o[2]:.0f} ms)", o)
o = act({"menu": "Format > Table > Insert Row"}); check(log()["status"] == "Menu Insert Row", f"nested menu ({o[2]:.0f} ms)", o)
# A GTK 4 menu takes the user's keyboard for a moment each time it opens: once above is enough there.
if not four: o = act({"menu": "Format > Table > Insert"}); check(o[1] and "Insert Column" in o[0] and log()["status"] == "Menu Insert Row", "a menu name that fits two commands presses neither", (o, log()["status"]))
if not four: o = act({"menu": "Format > Table > Del"}); check(not o[1] and log()["status"] == "Menu Delete Row", "a part that fits one will do", (o, log()["status"]))
o = act({"set": "Full name", "value": "word " * 100 + "THE END"}, {"expect": "THE END"}); check(not o[1], "words far into a long text are there", o)
o = act({"wait_gone": "THE END", "timeout": 1}); check(o[1], "and are not gone", o); act({"set": "Full name", "value": "Alice"})
o = act({"right_click": "Context Area"}, {"click": "Archive"}); check(log()["status"] == "Archived", "context menu", o)
o = act({"double_click": "Item 5"}); l = log(); check(l["row"] == 5 and l["rowDouble"] == 5, "double-click a table row", (o, l["row"], l["rowDouble"]))
# GTK 4 only tells about rows in view, so there the agent has to scroll.
far = [{"scroll": "Item 5", "to": "bottom"}, {"wait_for": "Item 2000"}] if four else []; row = 2000 if four else 200
o = act(*far, {"click": f"Item {row}"}); check(log()["row"] == row, f"select a row far out of view ({o[2]:.0f} ms)", (o, log()["row"]))
if not four: o = act({"click": "Item 1500"}); check(log()["row"] == 1500, f"and another ({o[2]:.0f} ms)", (o, log()["row"]))
if not four: o = act({"wait_gone": "Item 1900", "timeout": 1}); check(o[1], "a row out of view is not gone", o); o = act({"wait_gone": "Item 9900", "timeout": 3}); check(not o[1], "one that is not there is", o)

pic, err, ms = a.tool("screenshot", app="CuFixture"); check(not err, f"picture of the covered window ({ms:.0f} ms)", pic)
found = a.tool("state", app="CuFixture", find="CANVAS"); check("CANVAS TARGET" in found[0], f"text inside a picture is found ({found[2]:.0f} ms)", found)
n = len(log()["canvas"]); o = act({"click": "CANVAS TARGET"}); c = [e for e in log()["canvas"][n:] if e["kind"] != "move"]; check([e["kind"] for e in c] == ["down", "up"] and 40 < c[0]["x"] < 260, "click text found in a picture", (o, c))
size = tuple(map(int, re.match(r"(\d+)x(\d+)", pic).groups())); at = lambda x, y: [size[0] - 332 + x, 60 + y]
n = len(log()["canvas"]); o = act({"double_click": at(100, 100)}); c = log()["canvas"][n:]; check(any(e["type"] == 5 for e in c), "double-click by pixel", c)
n = len(log()["canvas"]); act({"right_click": at(100, 100)}); c = log()["canvas"][n:]; check(any(e["button"] == 3 for e in c), "right-click by pixel", c)
n = len(log()["canvas"]); act({"drag": at(50, 60), "to": at(150, 120)}); c = log()["canvas"][n:]; check(sum(e["kind"] == "move" and e["state"] & 256 for e in c) >= 8 and c[-1]["kind"] == "up" and abs(c[-1]["x"] - c[0]["x"] - 100) < 5, "drag by pixels", c)
n = len(log()["canvas"]); act({"click": at(100, 100), "mods": "ctrl+shift"}); c = [e for e in log()["canvas"][n:] if e["kind"] == "down"]; check(c and c[0]["state"] & 5 == 5, "click with modifier keys held", c)
n = len(log()["canvas"]); x = c[0]["x"]; o = act({"move": [60, 70]}, {"wait": 200}, {"click": at(100, 100)}); c = [e for e in log()["canvas"][n:] if e["kind"] == "down"]; check(c and abs(c[0]["x"] - x) < 3, "a pixel is still the same spot after the window moved", (o, x, c))
o = act({"click": [50, 5000]}); check(o[1] and "outside" in o[0], "a pixel outside the picture is an error", o)
act({"scroll": at(100, 100), "dy": -5}); check(log()["wheel"] == -5, "scroll", log()["wheel"])

o = act({"click": "Load Data"}, {"clik": "x"}); check(o[1] and "bad step" in o[0], "a misspelt step is refused before anything runs", o)
o = act({"click": "No Such Button"}, {"click": "Load Data"}); check(o[1] and "1 later step not run" in o[0] and "Load Data" in o[0], "a missing target stops the batch and lists what is there", o)
o = act({"wait_for": "never", "timeout": 1}); check(o[1] and o[2] < 2500, "wait_for gives up on time", o)
act({"set": "Full name", "value": "Alice"}, {"set": "Search items", "value": ""}, {"click": "Search items"})
for bad, says in (({"type": "x", "into": 42}, "into"), ({"type": "x", "target": "Full name"}, "into"), ({"quit": False}, "quit"), ({"click": "Load Data", "type": "x"}, "one action per step"), ({"set": "Full name", "value": ["x"]}, "value")):
    o = act({"set": "Full name", "value": "Changed"}, bad); l = log(); check(o[1] and "bad step" in o[0] and says in o[0] and l["name"] == "Alice" and l["search"] == "", f"refused before anything runs: {json.dumps(bad)}", (o, l["name"], l["search"]))
act({"set": "Full name", "value": ""}); o = act({"expect": "Full name", "value": ""}); check(not o[1], "an empty field is empty", o)
o = act({"expect": "Full name", "value": "Full name", "timeout": 0.3}); check(o[1] and "empty" in o[0], "and does not contain its own name", o)
i = re.search(r'^(e\d+) \w+ "Load Data"', a.tool("state", app="CuFixture")[0], re.M).group(1); o = act({"expect_gone": i, "timeout": 0.3}); check(o[1], "an element is not gone while it is there, asked by its id", o)
was = log()["status"]; o = act({"set": "Open Sheet", "value": "x"}); check(o[1] and "Confirm Sheet" not in a.tool("state", app="CuFixture")[0] and log()["status"] == was, "a value given to a button does not press it", o)
act({"set": "Full name", "value": "keep me"}); o = act({"click": "Search items"}, {"key": "ctrl+a"}, {"click": "Full name"}, {"key": "end"}, {"type": "!"}); check(log()["name"] == "keep me!", "ctrl+a in one field does not count in the next", (o, log()["name"]))
o = act({"type": "secret words", "into": "Search items"}); check("secret words" not in o[0].split("\n")[0] and "12 characters" in o[0], "what was typed is not repeated in the report", o)

typing = False; t.join(); time.sleep(0.2); u = user()
# While a dialog closes, X gives the keyboard to nobody for a moment, whoever closed it: a key pressed right then is gone.
if len(u["text"]) != typed: print(f"     {typed - len(u['text'])} of the user's {typed} keys lost")
check(set(u["text"]) == {"x"} and typed - 1 <= len(u["text"]) <= typed, f"the {typed} keys the user typed meanwhile arrived, at most one lost as the dialog closed, and nothing else did", (typed, u["text"]))
check(u["lost"] <= lost + 4 and u["clicks"] == 0, "the user's window got no clicks, and focus only blinked when a dialog opened and closed", u)
check(sh("xdotool", "getmouselocation").startswith("x:700 y:500"), "the user's pointer did not move", sh("xdotool", "getmouselocation"))
check("TheUser" in sh("xdotool", "getactivewindow", "getwindowname"), "the user's window is still in front")
o = act({"click": "I agree"}, foreground=True); check(log()["agree"] is False and "TheUser" in sh("xdotool", "getactivewindow", "getwindowname"), "a foreground act gives the screen back", o)
o = act({"click": "Later"}); time.sleep(2.2); check("TheUser" in sh("xdotool", "getactivewindow", "getwindowname") and "Confirm Sheet" in a.tool("state", app="CuFixture")[0], f"a dialog that opens after the act ({o[2]:.0f} ms) does not keep the front", (o, sh("xdotool", "getactivewindow", "getwindowname")))
act({"click": "Confirm Sheet"}, {"wait_gone": "Confirm Sheet"})
o = act({"focus": True}); check("CuFixture" in sh("xdotool", "getactivewindow", "getwindowname"), "focus brings the app to the front", o)
# An app that hangs.
was = log()["status"]; pid = str(app.pid); app.send_signal(signal.SIGSTOP)
hung = a.tool("state", app=pid); o = a.act(pid, {"click": "Load Data"})
app.send_signal(signal.SIGCONT); time.sleep(1.5)
check(hung[1] or "may be partial" in hung[0], "a hung app does not read as an empty window", hung)
check(o[1] and log()["status"] == was, "a click on it is not said to be done, and does not happen later", (o, was, log()["status"]))
o = a.act(pid, {"click": "Load Data"}, {"wait_for": "Loaded"}); check(not o[1] and "Loaded 42 records" in o[0], "and it works again afterwards", o)
if not four:  # a text reader that never ends
    os.mkdir(d + "/bin"); open(d + "/bin/tesseract", "w").write("#!/bin/sh\nexec sleep 600\n"); os.chmod(d + "/bin/tesseract", 0o755)
    os.environ["PATH"] = d + "/bin:" + os.environ["PATH"]; b = Agent(); o = b.tool("state", app=pid, find="NOWHERE TO BE SEEN"); b.close()
    check("took too long" in o[0] and o[2] < 45000, f"reading a picture is given up on ({o[2] / 1000:.0f} s)", o)
a.close(); check("cu " not in sh("xinput", "list") , "nothing is left behind in the X server", sh("xinput", "list"))
app.kill(); person.kill(); done()
