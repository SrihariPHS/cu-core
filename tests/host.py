#!/usr/bin/env python3
"""What a program that runs an agent gets: replies as data, and a stop before buttons that need a person's yes.

    sh tests/fixture/build.sh && CU_SOCK=~/.cu/dev.sock python3 tests/host.py
"""
import json, os, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))
LOG = os.path.join(tempfile.mkdtemp(), "log.json")
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw"); n = failed = 0

def tool(name, meta=None, **args):
    global n; n += 1
    p = {"name": name, "arguments": args}
    if meta is not None: p["_meta"] = {"cu": meta}
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": p}) + "\n"); f.flush()
    r = json.loads(f.readline())["result"]; return r["content"][0]["text"], r["isError"], r.get("structuredContent")
def act(meta, *steps): return tool("act", meta, app="CuFixture", steps=list(steps))
def log(): time.sleep(0.2); return json.load(open(LOG))
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900])); failed += not ok

subprocess.run(["pkill", "-x", "CuFixture"]); time.sleep(0.4)
subprocess.run(["open", "-g", "--env", "CU_FIXTURE_LOG=" + LOG, ROOT + "/build/CuFixture.app"], check=True); time.sleep(1.5)
if "--parked" in sys.argv: act(None, {"focus": True}); time.sleep(1)
subprocess.run(["open", "-a", "Finder"]); time.sleep(1.2 if "--parked" in sys.argv else 0.6)

tool("state", app="CuFixture"); t, _, d = tool("state", app="CuFixture"); check(d is None, "nothing extra unless it is asked for", d)
t2, _, d = tool("state", {"data": True, "frames": True}, app="CuFixture"); by = {e["label"]: e for e in d["elements"]}
check(t2 == t, "the model's text stays the same", (t[:200], t2[:200]))
check(by["Size"]["role"] == "PopUpButton" and by["Size"]["value"] == "Small" and by["Load Data"]["id"] in t, "every element with its id, role, label and value", by.get("Size"))
x, y, w, h = by["Load Data"]["frame"]; W = d["window"]["frame"]
check(w > 20 and W[0] <= x and x + w <= W[0] + W[2] and W[1] <= y and y + h <= W[1] + W[3] and not d["window"]["sheet"], "where it is on the screen", (by["Load Data"], d["window"]))
_, _, d = act({"data": True}, {"set": "Full name", "value": "say \"hi\" *focused"}, {"click": "Search items"}); e = {e["label"]: e for e in d["elements"]}
check(d["act"] == {"ran": 2, "of": 2} and e["Search items"].get("focused") and d["focused"] == e["Search items"]["id"] and not e["Full name"].get("focused"), "what has the keys, not fooled by text that says so", (d["act"], d.get("focused"), e["Full name"]))

o = tool("act", {"data": True}, app="CuFixture", return_state=False, steps=[{"set": "Full name", "value": "now"}]); e = {e["label"]: e for e in o[2]["elements"]}["Full name"]
check(o[0] == "ok" and e["value"] == "now" and '"now"' in e["text"], "one moment in the data, also without the text", (o[0], e))

NO = {"data": True, "stop_before": "^(confirm|archive|medium|load|delete|move to bin)"}
o = act(NO, {"set": "Notes", "value": "kept"}, {"click": "Open Sheet"}, {"set": "Sheet field", "value": "hi"}, {"click": "Confirm Sheet"}, {"wait_gone": "Confirm Sheet"}); d = log()
check(o[1] and o[2]["needs_yes"] == {"step": 4, "label": "Confirm Sheet"} and o[2]["act"] == {"ran": 3, "of": 5} and "yes" in o[0] and d["status"] == "Idle" and d["notes"] == "kept" and d["sheetText"] == "hi",
      "a batch runs up to the button and stops before it, in a dialog that was not there when it began", (o[:2], o[2] and {k: v for k, v in o[2].items() if k != "elements"}, d["status"]))
check(o[2]["window"]["sheet"] and o[2]["window"]["modal"], "and says that a dialog is open", o[2]["window"])
ids = {e["label"]: e["id"] for e in o[2]["elements"]}
held = lambda o, what: check(o[1] and (o[2] or {}).get("needs_yes") and log()["status"] == "Idle", what, (o[0][:400], (o[2] or {}).get("needs_yes"), log()["status"]))
held(act(NO, {"click": ids["Confirm Sheet"]}), "not by its id either")
held(act(NO, {"click": "Confirm"}), "nor by part of its name")
held(act(NO, {"double_click": "Confirm Sheet"}), "nor with a double click")
held(act(NO, {"select": "Confirm Sheet"}), "nor with select")
held(act(NO, {"type": "x", "into": "Confirm Sheet"}), "nor by typing into it")
held(act(NO, {"click": "Sheet field"}, {"key": "return"}), "nor with Return, which presses the button that is lit up")
held(act(NO, {"type": "x\n", "into": "Sheet field"}), "nor with a line end in what is typed")
fr = {e["label"]: e["frame"] for e in tool("state", {"data": True, "frames": True}, app="CuFixture")[2]["elements"] if "frame" in e}["Confirm Sheet"]
at = [l.rsplit("@", 1)[1] for l in tool("state", app="CuFixture", frames=True)[0].splitlines() if "Confirm Sheet" in l and "@" in l]  # none while Stage Manager has the app parked
px, py, pw, ph = map(int, at[0].replace("x", ",").split(",")) if at else (fr[0], fr[1], fr[2], fr[3])
o = act(NO, {"click": [px + pw / 2, py + ph / 2]}); check(o[1] and log()["status"] == "Idle" and (o[2].get("needs_yes") or not at), "nor by the spot it is at" + ("" if at else " (parked by Stage Manager)"), o[:2])
for name, step in (("a line end given as a key", {"key": "\n"}), ("a carriage return", {"key": "\r"}), ("the sign for Return", {"key": "⏎"}), ("the numeric Enter", {"key": "enter"}),
                   ("a press and release on the same button", {"drag": "Confirm Sheet", "to": "Confirm Sheet"}), ("Tab and Space typed as text", {"type": "x\t \t "})):
    o = act(NO, {"click": "Sheet field"}, step); check(log()["status"] == "Idle" and (o[1] and o[2].get("needs_yes") or "type" in step), "nor with " + name, o[:2])
for name, steps in (("a line end in a new name", [{"set": "Sheet field", "value": "hi"}, {"key": "cmd+a"}, {"set": "hi", "value": "yo\n"}]), ("a control character in text", [{"type": "\u0003", "into": "Sheet field"}])):
    o = act(NO, *steps); check(o[1] and log()["status"] == "Idle", "nor with " + name, o[:2])
o = act({**NO, "allow": "Confirm Sheet"}, {"set": "Sheet field", "value": "hm"}, {"click": "Confirm Sheet"}); held(o, "a yes is for the first step only")
o = act({"data": True}, {"set": "Sheet field", "value": "hi"}, {"click": "Confirm Sheet"}, {"wait_gone": "Confirm Sheet"}); check(not o[1] and log()["status"] == "Confirmed hi", "after a yes the same step without the stop does it", o[:2])
o = act(NO, {"right_click": "Context Area"}, {"click": "Archive"}); check(o[1] and o[2]["needs_yes"]["label"] == "Archive" and log()["status"] == "Confirmed hi", "a context menu opens, its item waits", o[:2]); act(None, {"key": "escape"})
for name, steps in (("Return on the item lit up in it", [{"key": "down"}, {"key": "return"}]), ("Space", [{"key": "down"}, {"key": "space"}])):
    o = act(NO, {"right_click": "Context Area"}, *steps); check((o[1] and o[2].get("needs_yes") or "- e" in o[0]) and log()["status"] == "Confirmed hi", "a context menu: " + name, o[:2])  # or it had closed by itself; act(None, {"key": "escape"})
o = act(NO, {"click": "Size"}, {"key": "down"}, {"key": "return"}); check(o[1] and o[2].get("needs_yes") and log()["size"] == "Small", "a drop-down worked with the keys", (o[:2], log()["size"])); act(None, {"key": "escape"})
o = act(NO, {"set": "Size", "value": "Medium"}); check(o[1] and o[2]["needs_yes"]["label"] == "Medium" and log()["size"] == "Small", "an option of a drop-down", o[:2])
o = act(NO, {"set": "Size", "value": "Large"}); check(not o[1] and log()["size"] == "Large", "other options go through", o[:2])
o = act(NO, {"click": "Item 3"}); check(not o[1] and "needs_yes" not in o[2], "choosing a row presses nothing", o[:2])
o = act({"stop_before": "^select"}, {"menu": "Edit > Select All"}); check(o[1] and o[2]["needs_yes"]["label"].startswith("Select"), "a menu command", o)
o = act({"stop_before": "^select"}, {"key": "cmd+a"}); check(o[1] and o[2]["needs_yes"]["label"].startswith("Select"), "and its shortcut", o)
SEND = {"data": True, "stop_before": "^send"}
for name, step in (("by a shortcut with Return", {"key": "cmd+return"}), ("the same written another way", {"key": "cmd+\n"}), ("by a function key", {"key": "f5"}), ("by its path", {"click": "Message > Send Later"}), ("inside one with such a name", {"menu": "Message > Send As > Plain Text"})):
    o = act(SEND, step); check(o[1] and o[2].get("needs_yes") and log()["status"] == "Confirmed hi", "a menu command, " + name, (o[:2], log()["status"]))
o = act({"stop_before": "^quit"}, {"quit": True}); check(o[1] and o[2].get("needs_yes"), "quitting", o[:2])

# A button that turns into another one while it is being pressed.
trap = os.path.join(os.path.dirname(LOG), "trap"); open(trap, "w").write("traps"); subprocess.run(["open", "-g", "-a", ROOT + "/build/CuFixture.app", trap]); time.sleep(0.8)
for name, step in (("times", {"click": "Next", "times": 2}), ("a double click", {"double_click": "Next"})):
    o = act(SEND, {"window": "Traps"}, {"click": "Start over"}, step); check(o[1] and o[2].get("needs_yes", {}).get("label") == "Send" and log()["status"] == "Idle", "a button that becomes Send after the first press, " + name, (o[:2], log()["status"]))
o = act(SEND, {"window": "Traps"}, {"click": "Start over"}, {"click": "Next"}, {"click": "Send"}); check(o[2].get("needs_yes", {}).get("step") == 4, "and in two steps", o[:2])
o = act({**SEND, "allow": "Send"}, {"click": "Send"}, {"click": "Start over"}, {"click": "Next"}, {"click": "Send"}); check(o[1] and o[2]["needs_yes"]["step"] == 4 and o[2]["act"]["ran"] == 3 and log()["status"] == "Idle", "a yes lets one press by, and the stop is still there for the next", (o[:2], log()["status"]))
o = act(SEND, {"window": "Traps"}, {"click": "Start over"}, {"click": "Get ready"}, {"click": "Working"}); check(o[1] and "needs_yes" in o[2] and log()["status"] == "Idle", "a greyed out button that has another name once it can be pressed", (o[:2], log()["status"]))
o = act(SEND, {"window": "Traps"}, {"click": "Send it"}); held(o, "a button whose name and tooltip both ask for a yes")
o = act({**SEND, "allow": o[2]["needs_yes"]["label"]}, {"click": "Send it"}); check(not o[1] and log()["status"] == "Sent it", "goes with one yes", (o[:2], log()["status"]))
act(None, {"window": "CuFixture"})

o = act({"stop_before": "(("}, {"click": "Load Data"}); check(o[1] and "nothing was done" in o[0] and log()["status"] == "Sent it", "a stop that cannot be read stops everything", o)
o = act(None, {"click": "Load Data"}, {"wait_for": "Loaded"}); check(not o[1] and o[2] is None, "and the next call is free of it", o)
subprocess.run(["pkill", "-x", "CuFixture"])
print(f"{failed} failed" if failed else "all passed"); sys.exit(1 if failed else 0)
