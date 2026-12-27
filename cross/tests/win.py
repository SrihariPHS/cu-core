#!/usr/bin/env python3
"""Standard Windows controls behind the user's window, judged by what the app itself saw.
On Windows:  py tests/win.py win_app.exe          (build it with the line at the top of win_app.c; CU = path of cu.exe)
On Linux:    CU="wine cu.exe" python3 tests/win.py win_app.exe     (needs a display)"""
import ctypes, json, os, shutil, subprocess, sys, tempfile, threading, time
import client
from client import check as judge
wine = [] if os.name == "nt" else ["wine"]
CU = client.CU.split() if wine else [client.CU]
native = lambda p: p if not wine else "Z:" + p.replace("/", "\\")
d = tempfile.mkdtemp(); LOG, USER = os.path.join(d, "app.json"), os.path.join(d, "user.json")
os.environ.update(CU_APP_LOG=native(LOG), CU_USER_LOG=native(USER))
client.CU = CU
class Agent(client.Agent):
    def __init__(self): self.p = subprocess.Popen([*CU, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0); self.n = 0; self.ask("initialize")
    def send(self, method, **params): self.n += 1; self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n").encode())
threading.Timer(150, lambda: (print("FAIL took too long", flush=True), os._exit(1))).start()
def app(name, *args): exe = os.path.join(d, name + ".exe"); shutil.copy(sys.argv[1], exe); return subprocess.Popen([*wine, exe, *args], stderr=subprocess.DEVNULL)
def log(path=LOG):
    time.sleep(0.15)
    for _ in range(20):
        try: return json.load(open(path, encoding="utf-8"))
        except (ValueError, OSError): time.sleep(0.05)
seen = 0; steals = []
def check(ok, what, *more):
    """Also notes the step in which the user's window stopped being in front."""
    global seen
    judge(ok, what, *more); now = log(USER)["lost"]
    if now != seen: print(f"     the user's window lost the front {now - seen}x here", flush=True); steals.append(what); seen = now
shop = app("shop"); time.sleep(3); user = app("person", "user"); time.sleep(2)
a = Agent(); act = lambda *s, **k: a.act("shop", *s, **k); start = seen = log(USER)["lost"]
out, _, ms = a.tool("state", app="shop"); check('TextField "Name"' in out and 'CheckBox "Gift wrap"' in out and '"Country" = "Australia"' in out, f"standard controls read ({ms:.0f} ms)", out)
o = act({"set": "Name", "value": "Grace Höpper"}, {"click": "Notes"}, {"type": "first line\nsecond line"}); l = log(); check(l["name"] == "Grace Höpper" and l["notes"] == "first line\nsecond line", f"set and type into fields ({o[2]:.0f} ms)", (o, l))
o = act({"replace": "Notes", "find": "second", "with": "last"}); check(log()["notes"] == "first line\nlast line", "edit part of a text", (o, log()))
o = act({"set": "Notes", "value": "a cat, a cat and a catalogue"}, {"replace": "Notes", "find": "cat", "with": "cat's cat", "all": True}); check(log()["notes"] == "a cat's cat, a cat's cat and a cat's catalogue" and "3 places" in o[0], "replace every place at once", (o, log()["notes"]))
o = act({"set": "Notes", "value": "één two three"}, {"select": "Notes", "find": "two"}, {"type": "2"}); check(log()["notes"] == "één 2 three", "select words in a text", (o, log()["notes"]))
o = act({"set": "Gift wrap", "value": True}, {"click": "Fast"}); l = log(); check(l["gift"] and l["speed"] == "fast", f"checkbox and radio button ({o[2]:.0f} ms)", (o, l))
o = act({"set": "Country", "value": "Brazil"}); check(log()["country"] == "Brazil", f"drop-down ({o[2]:.0f} ms)", (o, log()))
o = act({"set": "Colour", "value": "red"}); check(log()["colour"] == "red", "a drop-down that can be typed in takes any text", (o, log()))
o = act({"set": "Colour", "value": "Blue"}); check(log()["colour"] == "Blue", "and its own choices", (o, log()))
o = act({"set": "Gift wrap", "value": "maybe"}); check(o[1] and log()["gift"], "on or off takes nothing else", (o, log()))
o = act({"set": "Quantity", "value": 7}); check(log()["qty"] == 7, "slider", (o, log()))
if not wine: # Wine keeps menus to the process that made them
    o = act({"menu": "Format > Bold"}); l = log(); check(l["menus"] == 2 and "Marked bold" in o[0], f"menu command ({o[2]:.0f} ms)", (o, l))
o = act({"click": "Notes"}, {"key": "ctrl+n"}); l = log(); check(l["menus"] == 1 and l["key"] == "accelerator", "keyboard shortcut with Ctrl", (o, l))
o = act({"click": "Name"}, {"key": "end"}, {"type": "!"}, {"key": "backspace"}, {"key": "backspace"}); check(log()["name"] == "Grace Höppe", "single keys", (o, log()["name"]))
o = act({"click": "Load price"}, {"wait_for": "Price is"}); check("Price is $37" in o[0], f"wait for a slow result ({o[2]:.0f} ms)", o)
r = a.tool("screenshot", app="shop"); o = act({"click": [150, 385], "mods": "shift"}); l = log(); check(l["x"] > 0 and l["shift"] == 1, f"click a spot of the picture with Shift held ({l['x']}, {l['y']})", (r[0], o, l))
o = act({"click": "Save order"}, {"wait_for": "Order saved"}, {"click": "OK"}, {"wait_gone": "Order saved"}); check(log()["saved"] == 1 and not o[1], f"dialog opened, read and answered ({o[2]:.0f} ms)", o)
given = 0 # times a new window came up in front and the front was handed back
def handed_back(what, most=1):
    """Windows puts these windows in front as they open. The user must have the front again at once, and not lose it over and over."""
    global seen, given
    time.sleep(0.3); n = log(USER)["lost"] - seen; seen += n; given += n
    judge(n <= most and "[person] front" in a.tool("apps")[0], f"{what}: the user has the front again ({n}x away)", a.tool("apps")[0])
if not wine: # Windows' own Save dialog, and File Explorer
    where = os.path.join(d, "letter to Ann.txt"); same = lambda p, q: os.path.normcase(os.path.realpath(p)) == os.path.normcase(os.path.realpath(q))
    o = act({"menu": "File > Save as..."}, {"wait_for": "File name"}); handed_back("Save dialog")
    p = act({"set": "File name", "value": where}, {"click": "Save"}, {"wait_gone": "File name"}); time.sleep(0.3); check(same(log()["file"], where), f"saved under the name given ({o[2] + p[2]:.0f} ms)", (o, p, log()["file"]))
    q = act({"menu": "File > Save later..."}); time.sleep(2); handed_back(f"a dialog that opens after the act ({q[2]:.0f} ms)", 2)  # the dialog sometimes asks for the front twice while it opens, and is refused twice
    q = act({"wait_for": "File name"}, {"click": "Cancel"}, {"wait_gone": "File name"}); time.sleep(0.3); check(not q[1] and log()["file"] == "cancelled", "and can be answered", (q, log()["file"]))
    folder = os.path.join(d, "Papers"); os.mkdir(folder); [open(os.path.join(folder, n), "w").close() for n in ("draft.txt", "notes.md", "taken.txt")]
    a.tool("open", app="explorer", file=folder); handed_back("File Explorer")
    o = a.act("explorer", {"set": "draft", "value": "final.txt"}); check(sorted(os.listdir(folder)) == ["final.txt", "notes.md", "taken.txt"], f"a file renamed in File Explorer ({o[2]:.0f} ms)", (o, os.listdir(folder)))
    o = a.act("explorer", {"set": "notes", "value": "taken.txt"}); check(o[1] and len(os.listdir(folder)) == 3, "never over another file", (o, os.listdir(folder)))
    a.act("explorer", {"click": "Close Tab"}); handed_back("closing the folder")
b = Agent(); two = []; ts = [threading.Thread(target=lambda g=g, f=f, v=v: two.append(g.act("shop", *[{"set": f, "value": v + str(i)} for i in range(5)]))) for g, f, v in ((a, "Name", "a"), (b, "Notes", "b"))]
[t.start() for t in ts]; [t.join() for t in ts]; l = log(); check(l["name"] == "a4" and l["notes"] == "b4", "two agents in one app take turns", (two, l))
check(not steals or wine, "the user's window stayed in front throughout", steals)
o = a.act("shop", {"click": "Name"}, {"type": " front"}, foreground=True); check(log()["name"].endswith("front") and not o[1], f"with the app in front, and the user's window back after ({o[2]:.0f} ms)", (o, log()))
time.sleep(0.3); u = log(USER); front = a.tool("apps")[0]
# Windows itself refuses the front to apps in the background; Wine does not, there our guard takes it back each time.
check(u["lost"] <= start + given + (3 if wine else 1) and u["name"] == "" and "[person] front" in front, "the user's window is in front and got none of the keys", (start, given, u, front, o))
if not wine: # an app that hangs
    nt = ctypes.windll.ntdll; h = ctypes.c_void_p(int(shop._handle))
    was = log()["gift"]; nt.NtSuspendProcess(h)
    try: hung = a.tool("state", app="shop"); o = a.act("shop", {"click": "Gift wrap"})
    finally: nt.NtResumeProcess(h)
    time.sleep(2)
    check(hung[1] or "may be partial" in hung[0], "a hung app does not read as an empty window", hung)
    check(o[1] and log()["gift"] == was, "a click on it is not said to be done, and does not happen later", (o, was, log()["gift"]))
    o = a.act("shop", {"click": "Gift wrap"}); check(not o[1] and log()["gift"] != was, "and it works again afterwards", o)
o = act({"quit": True}); time.sleep(0.5); check(shop.poll() is not None or wine, "quit", o)
a.close(); b.close(); [p.kill() for p in (shop, user)]; print("all passed" if not client.failed else f"{client.failed} failed", flush=True); os._exit(client.failed > 0)
