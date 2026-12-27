#!/usr/bin/env python3
"""Real Windows apps behind the user's window: WPF, a page in Edge, Notepad and Calculator (WinUI on Windows 11).
    py tests/winapps.py win_app.exe [wpf|web|notepad|calc ...]        (win_app.exe: see win_app.c; CU = path of cu.exe)"""
import ctypes, json, os, shutil, subprocess, sys, tempfile, threading, time
import client
from client import Agent, check as judge
here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = os.path.join(d, "user.json"); WPF = os.path.join(d, "wpf.json"); WEB = os.path.join(d, "web.json")
os.environ.update(CU_USER_LOG=USER, CU_WPF_LOG=WPF, CU_APP_LOG=os.path.join(d, "app.json"))
which = sys.argv[2:] or ["wpf", "web", "notepad", "calc"]; started = []
def end(code): [subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True) for p in started]; subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"], capture_output=True); os._exit(code)
threading.Timer(150, lambda: (print("FAIL took too long", flush=True), end(1))).start()
def who():
    """The window in front, asked of Windows itself."""
    import ctypes; u = ctypes.windll.user32; u.GetForegroundWindow.restype = ctypes.c_void_p; h = u.GetForegroundWindow(); t, c, p = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(200), ctypes.c_ulong()
    u.GetWindowTextW(ctypes.c_void_p(h), t, 200); u.GetClassNameW(ctypes.c_void_p(h), c, 200); u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(p)); return f"{h} {t.value!r} {c.value!r} pid {p.value}"
def picture(name):
    import base64; r = a.ask("tools/call", name="screenshot", arguments={}); [open(name + ".jpg", "wb").write(base64.b64decode(c["data"])) for c in r["content"] if c.get("type") == "image"]
exe = os.path.join(d, "person.exe"); shutil.copy(sys.argv[1], exe); started.append(subprocess.Popen([exe, "user"])); time.sleep(2)
def read(path):
    time.sleep(0.3)
    for _ in range(40):
        try: return json.load(open(path, encoding="utf-8-sig"))
        except (ValueError, OSError): time.sleep(0.1)
    return {}
a = Agent(); lost = lambda: read(USER).get("lost", 0)
def check(ok, what, *more):
    """Says also in which step the user's window lost the front."""
    global step; judge(ok, what, *more); n = lost()
    if n != step: print(f"     the user's window lost the front {n - step}x here", flush=True); step = n
print("in front:", who(), flush=True); picture("start"); step = lost()
def in_front(what, most):
    """The user's window is in front again; `most`: how often an app may have been there for a blink."""
    global seen
    time.sleep(0.4); n = lost(); check("[person] front" in a.tool("apps")[0] and n - seen <= most and not read(USER)["name"], f"{what}: the user's window is in front ({n - seen}x away)", (read(USER), a.tool("apps")[0])); seen = n
seen = lost()
if "[person] front" not in a.tool("apps")[0]: a.act("person", {"focus": True}); print("after focus:", who(), flush=True)
def until(app, text, seconds=30):
    end = time.time() + seconds; o = ("", True, 0)
    while time.time() < end:
        o = a.tool("state", app=app)
        if text in o[0]: break
        time.sleep(0.3)
    return o

if "wpf" in which:
    SHOP = "WPF shop"
    started.append(subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-WindowStyle", "Hidden", "-File", os.path.join(here, "wpf_app.ps1")]))
    act = lambda *s, **k: a.act(SHOP, *s, **k); log = lambda: read(WPF)
    o = until(SHOP, "Save order"); print(o[0][:2500]); in_front("WPF window opened", 2)
    check('TextField "Name"' in o[0] and 'CheckBox "Gift wrap"' in o[0] and 'Row' in o[0], f"WPF controls read ({o[2]:.0f} ms)", o)
    o = act({"set": "Name", "value": "Grace Höpper"}, {"click": "Notes"}, {"type": "first line\nsecond line"}); l = log(); check(l["name"] == "Grace Höpper" and l["notes"].replace("\r", "") == "first line\nsecond line", f"set and type into fields ({o[2]:.0f} ms)", (o, l))
    o = act({"replace": "Notes", "find": "second", "with": "last"}); check(log()["notes"].replace("\r", "") == "first line\nlast line", "edit part of a text", (o, log()))
    o = act({"set": "Secret", "value": "s3cret"}); check(log()["secret"] == "s3cret", "a password field", (o, log()["secret"]))
    o = act({"set": "Gift wrap", "value": True}, {"click": "Fast"}); l = log(); check(l["gift"] and l["fast"], f"checkbox and radio button ({o[2]:.0f} ms)", (o, l))
    o = act({"set": "Country", "value": "Brazil"}); check(log()["country"] == "Brazil", f"drop-down ({o[2]:.0f} ms)", (o, log()))
    o = act({"click": "Country"}, {"click": "Japan"}); check(log()["country"] == "Japan", f"open a drop-down and click a choice ({o[2]:.0f} ms)", (o, log()))
    o = act({"set": "Quantity", "value": 7}); check(log()["qty"] == 7, "slider", (o, log()))
    o = act({"click": "Order 3"}); check(log()["order"] == "Order 3", f"choose a row ({o[2]:.0f} ms)", (o, log()))
    o = act({"click": "Order 400"}); check(log()["order"] == "Order 400", f"choose a row far out of view ({o[2]:.0f} ms)", (o, log()))
    o = act({"menu": "File > Mark"}); check(log()["marked"] == 1, f"menu command ({o[2]:.0f} ms)", (o, log()))
    o = act({"menu": "File > Ask..."}, {"wait_for": "Really?"}, {"click": "Yes"}, {"wait_gone": "Really?"}); check(log()["asked"] == "Yes", f"a question answered ({o[2]:.0f} ms)", (o, log()))
    o = act({"menu": "File > Ask..."}, {"wait_for": "Something else"}); check(o[1] and "asks something first" in o[0] and "Really?" in o[0] and o[2] < 4000, f"a wait that a question holds up says so ({o[2]:.0f} ms)", o); act({"click": "No"})
    o = act({"click": "Load price"}, {"wait_for": "Price is"}); check("Price is $37" in o[0], f"wait for a slow result ({o[2]:.0f} ms)", o)
    o = act({"click": "Name"}, {"key": "end"}, {"type": "!"}, {"key": "backspace"}, {"key": "backspace"}); check(log()["name"] == "Grace Höppe", "single keys", (o, log()["name"]))
    o = act({"set": "Notes", "value": "one\ntwo"}, {"click": "Notes"}, {"key": "ctrl+home"}, {"key": "end"}, {"type": "!"}, {"key": "ctrl+end"}, {"key": "shift+home"}, {"type": "2"}); check(log()["notes"].replace("\r", "") == "one!\n2", "keys that move and select in a text of two lines", (o, log()["notes"]))
    o = act({"click": "Save order"}); check(log()["saved"] == 1, "button", (o, log()))
    in_front("working in WPF", 2)
    b = Agent(); two = []; ts = [threading.Thread(target=lambda g=g, f=f, v=v: two.append(g.act(SHOP, *[{"set": f, "value": v + str(i)} for i in range(5)]))) for g, f, v in ((a, "Name", "a"), (b, "Notes", "b"))]
    [t.start() for t in ts]; [t.join() for t in ts]; l = log(); check(l["name"] == "a4" and l["notes"] == "b4", "two agents in one app take turns", (two, l)); b.close()

    for text in ("first line\nand a second line", "two  spaces"):
        o = act({"click": "Draft"}, {"key": "ctrl+a"}, {"type": text}, foreground=True)
        got = log()["draft"].replace("\r", "")
        check(not o[1] and got == text, "replace all text across an editor redraw, including line endings", (o, got))
    in_front("foreground edits in WPF", 2)
    # An app that hangs.
    nt = ctypes.windll.ntdll; h = ctypes.c_void_p(int(started[-1]._handle))
    was = log()["gift"]; nt.NtSuspendProcess(h)
    try: hung = a.tool("state", app=SHOP); o = a.act(SHOP, {"click": "Gift wrap"})
    finally: nt.NtResumeProcess(h)
    time.sleep(2)
    check(hung[1] or "may be partial" in hung[0], "a hung app does not read as an empty window", hung)
    check(o[1] and log()["gift"] == was, "a click on it is not said to be done, and does not happen later", (o, was, log()["gift"]))
    o = a.act(SHOP, {"click": "Gift wrap"}); check(not o[1] and log()["gift"] != was, "and it works again afterwards", o)
    # Bringing up a window is not sufficient. A foreground hover must move the real pointer for that act only.
    import ctypes, ctypes.wintypes
    point = ctypes.wintypes.POINT()
    def cursor():
        assert ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y
    was = cursor()
    try:
        ctypes.windll.user32.SetCursorPos(2, 2)
        fg = act({"hover": "Name"}, foreground=True); moved = cursor()
        bg = act({"hover": "Notes"})
        check(not fg[1] and not bg[1] and moved != (2, 2) and cursor() == moved, "only a foreground hover moves the real pointer", (fg, bg, moved, cursor()))
        in_front("foreground hover in WPF", 1)
    finally:
        ctypes.windll.user32.SetCursorPos(*was)

if "web" in which:
    edge = next((p for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"), os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")) if os.path.exists(p)), None)
    started.append(subprocess.Popen([sys.executable, os.path.join(here, "..", "..", "tests", "web", "serve.py"), "8931", WEB], stderr=subprocess.DEVNULL)); time.sleep(1)
    seen = lost(); started.append(subprocess.Popen([edge, "--user-data-dir=" + os.path.join(d, "edge"), "--no-first-run", "--no-default-browser-check", "--new-window", "http://127.0.0.1:8931/"])); time.sleep(4)
    a.tool("act", app="person", steps=[{"focus": True}]); seen = lost()
    act = lambda *s, **k: a.act("msedge", *s, **k); log = lambda: read(WEB)
    o = until("msedge", "Order form"); print(o[0][:1800]); check('TextField "Name"' in o[0] and 'Button "Place order"' in o[0], f"a page in Edge reads as a form ({o[2]:.0f} ms, {len(o[0])} characters)", o)
    o = act({"set": "Name", "value": "Grace"}, {"set": "Email", "value": "grace@example.com"}); l = log(); check(l.get("name") == "Grace" and l.get("email") == "grace@example.com", f"set text fields ({o[2]:.0f} ms)", (o, l))
    o = act({"click": "Comments"}, {"type": "leave at dörr"}); check(log().get("comments") == "leave at dörr", f"type into a text area ({o[2]:.0f} ms)", (o, log().get("comments")))
    o = act({"set": "Country", "value": "Brazil"}); check(log().get("country") == "Brazil", f"choose from a drop-down ({o[2]:.0f} ms)", (o, log().get("country")))
    o = act({"set": "Gift wrap", "value": True}, {"click": "Fast"}); l = log(); check(l.get("gift") is True and l.get("speed") == "fast", "checkbox and radio button", (o, l))
    o = act({"set": "Quantity", "value": 5}); check(log().get("qty") == "5", "slider", (o, log().get("qty")))
    o = act({"click": "Load price"}, {"wait_for": "Price is"}); check("Price is $37" in o[0], f"wait for a slow result ({o[2]:.0f} ms)", o)
    o = act({"click": "Ask me"}, {"wait_for": "Really?"}, {"click": "OK"}, {"wait_gone": "Really?"}); check(log().get("asked") is True, f"a question of the page ({o[2]:.0f} ms)", (o, log().get("asked")))
    o = act({"set": "Water, February", "value": "31"}); t = [l for l in a.tool("state", app="msedge")[0].splitlines() if any(w in l for w in ("January", "Water", "Gas"))]; print("\n".join(t)); check(log().get("bill") == "2=31" and any('"Gas | 7 | 7 | 9"' in l for l in t), "a box in a table of the page, known by its row and column, and saved", (o, log().get("bill"), t))
    o = act({"click": "Add a candle"}, {"click": "Add a candle"}, {"click": "Add a candle"}); check(log().get("candles") == 3, "press a button three times that the page draws anew each time", (o, log().get("candles")))
    o = act({"click": "Place order"}, {"wait_for": "Order placed"}); check(log().get("submitted") and "Order placed for Grace" in o[0], f"press a button far below the fold ({o[2]:.0f} ms)", o)
    in_front("working in Edge", 3)
    for n, steps in [(4, [{"click": "Add a ticket", "times": 4}]), (7, [{"click": "Add a ticket"}] * 3)]:
        o = act(*steps, {"wait_for": f"{n} tickets", "timeout": 3})
        check(not o[1] and log().get("tickets") == n, "every press counted across delayed button redraws", (o, log()))
    in_front("delayed presses in Edge", 0)

if "notepad" in which:
    p = os.path.join(d, "letter to Ann.txt"); open(p, "w").write("Dear Ann,\nsee you on Monday.\n")
    o = a.tool("open", app="notepad", file=p); o = until("notepad", "Monday"); print(o[0][:1500]); check("Monday" in o[0], f"a file opened in Notepad ({o[2]:.0f} ms)", o); in_front("Notepad opened", 3)
    o = a.act("notepad", {"replace": "Text", "find": "Monday", "with": "Friday"}) if "Text" in o[0] else o
    q = a.act("notepad", {"key": "ctrl+end"}, {"type": "Yours, Bob"}, {"key": "ctrl+s"}); time.sleep(1); t = open(p, encoding="utf-8").read().replace("\r", ""); check("Friday" in t and t.endswith("Yours, Bob"), f"edited, written on and saved ({o[2] + q[2]:.0f} ms)", (o, q, t))
    in_front("working in Notepad", 2); o = a.tool("open", app="explorer", file=p); time.sleep(1); print(o[0][:700]); o = a.tool("state", app="explorer"); check(any("letter to Ann" in l and "*selected" in l for l in o[0].splitlines()), "a file shown in File Explorer, and chosen", o); in_front("File Explorer opened", 3)
    q = a.act("explorer", {"set": "letter to Ann", "value": "letter to Bob.txt"}); check(os.path.exists(os.path.join(d, "letter to Bob.txt")), f"and renamed there ({q[2]:.0f} ms)", q); o = a.act("notepad", {"quit": True}); print(o[0][:300])

if "calc" in which:
    o = a.tool("open", app="calc"); o = until("Calculator", '"Equals"', 15); n = lambda new, old: new if f'"{new}"' in o[0] else old
    if '"Equals"' not in o[0]: check(False, "Calculator", o)
    else:
        in_front("Calculator opened", 3)
        o = a.act("Calculator", {"click": n("Seven", "7")}, {"click": n("Multiply by", "Multiply")}, {"click": n("Six", "6")}, {"click": "Equals"}); check("42" in o[0], f"a sum in Calculator ({o[2]:.0f} ms)", o); in_front("working in Calculator", 1)
picture("end-" + which[0]); print("all passed" if not client.failed else f"{client.failed} failed", flush=True); end(client.failed > 0)
