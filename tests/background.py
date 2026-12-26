#!/usr/bin/env python3
"""Real apps in the background: Save panels, Finder renames, menus. Works in its own temporary folder.

    sh tests/textedit.sh && CU_SOCK=~/.cu/dev.sock python3 tests/background.py

Documents are tested in a private copy of TextEdit, never next to real ones.
"""
import glob, json, os, re, socket, subprocess, sys, tempfile, time

from finder import remove_test_folder

SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw"); n = 0; failed = 0
if subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0: sys.exit("not started: Calculator is open, and these tests use and quit it")
DIR = tempfile.mkdtemp(prefix="cu-background-test-", dir=os.path.expanduser("~")); os.makedirs(DIR + "/inner")  # a new one each time: it is deleted at the end

def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]
    return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def act(app, *steps): return tool("act", app=app, steps=list(steps))
def agent():
    """Another agent: a connection of its own."""
    c = socket.socket(socket.AF_UNIX); c.connect(SOCK); g = c.makefile("rw")
    def call(name, **args):
        g.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); g.flush()
        r = json.loads(g.readline())["result"]; return r["content"][0]["text"], r["isError"]
    call.keep = c
    return call
def front(): return next((l.split(" [")[0] for l in tool("apps")[0].splitlines() if l.endswith(" front")), "?")
def read(p): return subprocess.run(["textutil", "-convert", "txt", "-stdout", p], capture_output=True, text=True).stdout if os.path.exists(p) else None
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900])); failed += not ok

subprocess.run(["pkill", "-f", "CuTextEdit.app"]); time.sleep(0.4)
# What an interrupted run left unsaved in this private copy would come up again as a pile of windows, and a question on quitting.
for left in glob.glob(os.path.expanduser("~/Library/Containers/dev.cu-core.textedit/Data/Library/Autosave Information/Unsaved CuTextEdit *")): os.remove(left)
subprocess.run(["open", "-g", "-F", "-a", os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/build/CuTextEdit.app"], check=True); time.sleep(1)
open(DIR + "/doc.txt", "w").write("alpha beta gamma\n"); open(DIR + "/a.txt", "w").write("a")
subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8); check(front() == "Finder", "Finder is in front")

sums = [act("Calculator", {"key": "escape"}, *[{"click": d} for d in "73"], {"click": "Multiply"}, {"click": "8"}, {"click": "Equals"}) for _ in range(2)]
check(all("584" in o[0] for o in sums), f"Calculator, started if needed ({sums[0][2]:.0f} ms, then {sums[1][2]:.0f}); the answer shows even when it is the same again", sums)
out = act("Calculator", {"key": "escape"}, {"click": "9"}, {"click": "×"}, {"click": "8"}, {"click": "="})
check("72" in out[0], "keys can be named by the symbol drawn on them (× is Multiply)", out)
o = tool("open", app="CuTextEdit", file=DIR + "/doc.txt"); check("alpha beta gamma" in o[0], "open a file in an app", o)
o = act("CuTextEdit", {"replace": "First Text View", "find": "beta", "with": "BETA"}, {"key": "cmd+down"}, {"type": "the end"}, {"key": "cmd+s"}); time.sleep(0.5)
check(open(DIR + "/doc.txt").read() == "alpha BETA gamma\nthe end", "edit and save with cmd+s, exactly as typed (no autocorrect)", (o, open(DIR + "/doc.txt").read()))
act("CuTextEdit", {"key": "cmd+a"}, {"type": "alpha BETA gamma\nthe end"}, {"key": "cmd+s"}); time.sleep(0.4)
check(open(DIR + "/doc.txt").read() == "alpha BETA gamma\nthe end", "typing the same text over itself does not double it", open(DIR + "/doc.txt").read())
o = act("CuTextEdit", {"key": "right"}, {"key": "cmd+x"}); check("greyed out" in o[0] and "Cut" in o[0], "a shortcut that is greyed out is not passed off as done", o)
o = act("CuTextEdit", {"key": "cmd+a"}); check("selected" in o[0], "cmd+a selects in a background window", o)
o = tool("state", app="CuTextEdit", menu="File"); check("Export as PDF…\n" in o[0] and "Save  (cmd+s)" in o[0] and front() == "Finder", f"a menu listed in the background does not call its commands disabled ({o[2]:.0f} ms)", o)
o = act("CuTextEdit", {"click": "Format > Make Rich Text"}); check(not o[1] and "is a menu" not in o[0], "a menu path given to click is a menu command", o); act("CuTextEdit", {"click": "Format > Make Plain Text"}, {"wait": 200}); act("CuTextEdit", {"click": "OK"})
o = act("CuTextEdit", {"click": "Format"}); check(o[1] and '{menu:"Format > ...' in o[0], "a menu's name alone says how to use it", o)
act("CuTextEdit", {"key": "cmd+w"})
# What was just typed counts as a change: closing asks about it.
kept = []
for i in range(6):
    o = act("CuTextEdit", {"key": "cmd+n"}, {"type": f"note {i}"}, {"key": "cmd+w"}); t = tool("state", app="CuTextEdit")[0]; kept.append("Delete" in t and "Save" in t)
    if kept[-1]: act("CuTextEdit", {"click": "Delete"}, {"wait": 200})
check(all(kept), "a new document closed right after typing asks whether to save it", kept)
# Another agent left its Save panel open.
other = socket.socket(socket.AF_UNIX); other.connect(SOCK); g = other.makefile("rw")
def theirs(*steps):
    g.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "act", "arguments": {"app": "CuTextEdit", "steps": list(steps)}}}) + "\n"); g.flush(); return json.loads(g.readline())["result"]["content"][0]["text"]
theirs({"key": "cmd+n"}, {"type": "their text"}, {"key": "cmd+s"}, {"wait_for": "Save As"})
o = act("CuTextEdit", {"key": "cmd+n"}, {"type": "my text"}, {"key": "cmd+s"}, {"set": "Save As:", "value": f"{DIR}/inner/mine"}, {"click": "Save"}); time.sleep(0.6); mine = read(f"{DIR}/inner/mine.rtf")
check(mine is None and o[1] or mine and mine.strip() == "my text", "another agent's Save panel is never filled in for one's own document", (o, mine))
theirs({"click": "Cancel"}, {"wait": 300}, {"key": "cmd+w"}, {"wait": 300}); theirs({"click": "Delete"})
if mine: act("CuTextEdit", {"key": "cmd+w"})
# A folder with far more files than are in view, in a list, by names that say nothing about where they are.
many = DIR + "/many"; os.mkdir(many); words = "amber birch cedar delta ember fjord grove hazel iris jade kelp lilac maple north ocean pearl quartz river stone tulip".split()
names = sorted(f"{a} {b} {c}.txt" for a in words for b in words for c in words[:4]); [open(f"{many}/{x}", "w").close() for x in names]
tool("open", app="Finder", file=many); act("Finder", {"key": "cmd+2"}, {"wait": 1500}); took = []
for i in (200, 900, 1500): o = act("Finder", {"click": names[i]}); took.append(o[2]); check(not o[1] and f'"{names[i]} |' in o[0] and "*selected" in o[0], f"file {i} of {len(names)} by its name ({o[2]:.0f} ms)", o)
check(sorted(took)[1] < 1000, "without looking at every one of them", took)
o = act("Finder", {"wait_for": names[1100]}, {"click": names[1100]}, {"click": names[400], "mods": "cmd"}); check(not o[1] and "2 of 1,600 selected" in o[0].replace("1600", "1,600") and o[2] < 4000, f"wait for one, choose it and add another ({o[2]:.0f} ms)", o)
o = act("Finder", {"click": "stone tulip"}); check(o[1] and "fits" in o[0] and "stone tulip amber" in o[0], "a name that fits several is still an error that lists them", o)
act("Finder", {"key": "cmd+w"})
yard = DIR + "/yard"; os.makedirs(yard + "/bin"); [open(f"{yard}/{x}.txt", "w").close() for x in ("one", "two", "three")]
tool("open", app="Finder", file=yard); act("Finder", {"key": "cmd+2"}, {"wait": 900})
o = tool("act", app="Finder", foreground=True, steps=[{"drag": "two.txt", "to": "bin"}]); time.sleep(0.8); check(os.listdir(yard + "/bin") == ["two.txt"], f"a file dragged into a folder in list view ({o[2]:.0f} ms)", (o, os.listdir(yard), os.listdir(yard + "/bin")))
o = act("Finder", {"key": "cmd+shift+n"}, {"type": "party 🎉\n"}); time.sleep(0.8); check("party 🎉" in os.listdir(yard), "a folder with an emoji in its name", (o, os.listdir(yard)))
act("Finder", {"key": "cmd+w"})
# A command that asks something ("Go to Folder…") hangs its question on the app's top window: it has to be this agent's, also when
# another agent has opened one over it since. And the box has to be there for keys that follow at once, and for the next act.
for x in ("mine", "theirs"): os.makedirs(f"{DIR}/{x}"); open(f"{DIR}/{x}/letter.txt", "w").close(); os.makedirs(f"{DIR}/{x}/in {x}")
at = lambda w, a=tool: a("state", app="Finder")[0].count(f'"in {w} |') == 1
o = tool("open", app="Finder", file=DIR + "/mine/letter.txt"); act("Finder", {"key": "cmd+2"}, {"wait": 400}); check(at("mine") and "*selected" in "".join(l for l in tool("state", app="Finder")[0].splitlines() if '"letter.txt |' in l), "a file opened in Finder is shown, and chosen, in its folder", o)
other = agent(); other("open", app="Finder", file=DIR + "/theirs"); time.sleep(0.6)
o = act("Finder", {"key": "cmd+shift+g"}, {"key": "cmd+a"}, {"type": DIR + "/yard"}, {"key": "enter"}, {"wait_for": "party 🎉"}); check(not o[1] and at("theirs", other), f"Go to Folder in a window that lies under another agent's ({o[2]:.0f} ms)", (o, other("state", app="Finder")[0][:300]))
o = act("Finder", {"key": "cmd+shift+g"}); time.sleep(1.5); p = act("Finder", {"type": DIR + "/mine"}, {"key": "enter"}, {"wait_for": "in mine"}); check(not p[1] and at("theirs", other), f"the same in two acts, with a pause ({o[2]:.0f} + {p[2]:.0f} ms)", (o, p))
o = act("Finder", {"key": "cmd+shift+g"}, {"wait_for": "Go to Folder"}, {"key": "escape"}); check(not o[1] and o[2] < 3000, f"waiting for a question by the name of its command ({o[2]:.0f} ms)", o)
other("act", app="Finder", steps=[{"key": "cmd+w"}]); act("Finder", {"key": "cmd+w"})
# Twice: the panel opens collapsed or expanded, and remembers which.
for i, name in enumerate(("one", "two")):
    o = act("CuTextEdit", {"key": "cmd+n"}, {"type": f"saved {name}"}, {"key": "cmd+s"}, {"set": "Save As:", "value": f"{DIR}/inner/{name}"}, {"click": "Save"}, {"wait_gone": "Save As"}); time.sleep(0.4)
    check(read(f"{DIR}/inner/{name}.rtf") in (f"saved {name}", f"saved {name}\n"), f"save a new document to a folder in one batch ({o[2]:.0f} ms)", o)
    act("CuTextEdit", {"key": "cmd+w"})
o = act("CuTextEdit", {"key": "cmd+n"}, {"type": "x"}, {"key": "cmd+s"}, {"set": "Where:", "value": DIR + "/nowhere"}); check(o[1] and "no folder" in o[0], "a folder that does not exist is refused", o)
act("CuTextEdit", {"click": "Cancel"}, {"key": "cmd+w"}, {"wait": 300}); act("CuTextEdit", {"click": "Delete"})
# A document that is already open must survive work on a new one, even when the new window opens during a wait.
tool("open", app="CuTextEdit", file=DIR + "/doc.txt")
o = act("CuTextEdit", {"key": "cmd+n"}, {"wait": 400}, {"set": "First Text View", "value": "in the new one"}, {"expect": "in the new one"})
doc = tool("state", app="CuTextEdit", window="doc.txt")[0]; check("the end" in doc and "in the new one" not in doc, "text goes to the window that opened during a wait, not to the old one", (o, doc[:300]))
open(DIR + "/inner/other.txt", "w").write("opened through the panel")
# Twice: the second time the panel comes up in the folder it was in last.
for i in range(2):
    act("CuTextEdit", {"window": "other.txt"}, {"key": "cmd+w"})
    o = act("CuTextEdit", {"window": "doc.txt"}, {"key": "cmd+o"}, {"wait": 800}, {"key": "cmd+shift+g"}, {"type": DIR + "/inner/other.txt"}, {"key": "return"}, {"wait": 500}, {"click": "Open"}, {"wait_for": "opened through the panel"})
    doc = tool("state", app="CuTextEdit", window="doc.txt")[0]; check(not o[1] and DIR not in doc.split("TextArea", 1)[-1][:200], f"open a file through the Open panel ({o[2]:.0f} ms)", (o, doc[:300]))
o = act("CuTextEdit", {"window": "doc.txt"}, {"menu": "File > Export as PDF…"}, {"set": "Export As:", "value": f"{DIR}/inner/sheet"}, {"click": "Save"}, {"wait_gone": "Save As"}); time.sleep(0.6)
check(os.path.exists(DIR + "/inner/sheet.pdf"), f"export into a folder in one batch ({o[2]:.0f} ms)", (o, os.listdir(DIR + "/inner")))
act("CuTextEdit", {"window": "Untitled"}, {"key": "cmd+w"}, {"click": "Delete"})  # or it is back at the next start
for w in ("other.txt", "doc.txt"): act("CuTextEdit", {"window": w}, {"key": "cmd+w"})
now = front(); check(now == "Finder", "Finder stayed in front", now)

# Finder builds its list, icon and column views quite differently.
for view, key in (("list", "cmd+2"), ("icon", "cmd+1"), ("column", "cmd+3"), ("list", "cmd+2")):
    NAMES = f"{DIR}/{view} {time.time():.0f}"; os.makedirs(NAMES); open(NAMES + "/a.txt", "w").write("a"); open(NAMES + "/other.txt", "w").write("o")
    tool("open", app="Finder", file=NAMES); act("Finder", {"key": key}); time.sleep(0.6)
    for other in ("Finder", "Calculator"):  # with Finder in front, then behind
        if other != "Finder": act(other, {"focus": True})
        tool("open", app="Finder", file=NAMES); src, dst = ("a", "b") if other == "Finder" else ("b", "c")
        o = act("Finder", {"click": f"{src}.txt"}, {"key": "return"}, {"key": "cmd+a"}, {"type": f"{dst}.txt"}, {"key": "return"}); time.sleep(0.5)
        check(os.path.exists(f"{NAMES}/{dst}.txt"), f"{view} view: rename a file, {other} in front", (o, os.listdir(NAMES)))
    o = act("Finder", {"set": "c.txt", "value": "renamed.txt"}, {"key": "cmd+shift+n"}, {"set": "untitled folder", "value": "Archive"}); time.sleep(0.4)
    check(os.path.exists(NAMES + "/renamed.txt") and os.path.isdir(NAMES + "/Archive"), f"{view} view: set renames a file and a new folder in one batch ({o[2]:.0f} ms)", (o, os.listdir(NAMES)))
    # The way most agents go about it: no select-all before the full name, no wait before the folder's name.
    open(NAMES + "/plain.txt", "w").write("p")
    time.sleep(0.6)
    o = act("Finder", {"wait_for": "plain.txt"}, {"click": "plain.txt"}, {"key": "return"}, {"type": "typed.txt"}, {"key": "return"}, {"key": "cmd+shift+n"}, {"type": "Box"}, {"key": "return"}); time.sleep(0.5)
    check(os.path.exists(NAMES + "/typed.txt") and os.path.isdir(NAMES + "/Box") and not os.path.exists(NAMES + "/untitled folder"), f"{view} view: a name typed the short way: no second extension, no lost letters ({o[2]:.0f} ms)", (o, os.listdir(NAMES)))
    o = act("Finder", {"click": "typed.txt"}); check(any("typed.txt" in l and "*selected" in l for l in o[0].splitlines()), f"{view} view: a selected file still says its name", o)
    o = act("Finder", {"click": "typed.txt"}, {"key": "return"}, {"type": "typed.md"}, {"key": "return"}); time.sleep(0.4); check('name now ends in ".txt"' in o[0], f"{view} view: a new extension typed over the first part is pointed out", o)
    o = act("Finder", {"key": "cmd+shift+n"}, {"set": "Box", "value": "Crate"}); time.sleep(0.5)
    check(os.path.isdir(NAMES + "/Crate"), f"{view} view: set renames an item while another name is still open", (o, os.listdir(NAMES)))
    o = act("Finder", {"click": "typed.md.txt"}, {"click": "other.txt", "mods": "cmd"}, {"click": "renamed.txt", "mods": "cmd"}); time.sleep(0.2)
    chosen = {m[0] for l in tool("state", app="Finder")[0].splitlines() if "*selected" in l for m in [re.findall(r'"([^"|]+?\.txt)[" ]', l)] if m}
    check(chosen >= {"typed.md.txt", "other.txt", "renamed.txt"} and not o[1], f"{view} view: choose three files in one batch ({o[2]:.0f} ms)", (chosen, tool("state", app="Finder")[0]))
    o = act("Finder", {"key": "cmd+x"}); check("greyed out" in o[0], f"{view} view: cutting files, which Finder does not do, is said", o)
    o = act("Finder", {"click": "other.txt"}, {"key": "cmd+d"}, {"wait_for": "other copy.txt"}); check("greyed out" not in o[0] and os.path.exists(NAMES + "/other copy.txt"), f"{view} view: and a shortcut that works is not called greyed out", o)
    o = act("Finder", {"right_click": "Crate"}); menu = [l for l in o[0].splitlines() if "MenuItem" in l]
    check(any("(submenu)" in l for l in menu) and len(menu) < 45, f"{view} view: a context menu lists its submenus closed ({len(menu)} lines)", o)
    act("Finder", {"key": "escape"})
    # Close this folder's own window, by its unique name: once the folder is gone, Finder would show its parent in it.
    for _ in range(3):
        if act("Finder", {"window": os.path.basename(NAMES)}, {"click": "close window"}, {"wait_gone": os.path.basename(NAMES)})[1]: break
check(front() == "Calculator", "Calculator stayed in front")
check(not [w for w in tool("state", app="Finder", all=True)[0].splitlines() if w.startswith("# window") and re.search(r'"(list|icon|column) \d+"', w)], "no Finder window of these tests is left open")
tool("quit", app="Calculator"); subprocess.run(["pkill", "-f", "CuTextEdit.app"]); remove_test_folder(DIR)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
