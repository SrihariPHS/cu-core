#!/usr/bin/env python3
"""Real Windows apps behind the user's window: WPF, a page in Edge, Notepad and Calculator (WinUI on Windows 11).
    py tests/winapps.py win_app.exe [wpf|web|notepad|calc ...]        (win_app.exe: see win_app.c; CU = path of cu.exe)"""
import json, os, shutil, subprocess, sys, tempfile, threading, time
import client
from client import Agent, check
here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = os.path.join(d, "user.json"); WPF = os.path.join(d, "wpf.json"); WEB = os.path.join(d, "web.json")
os.environ.update(CU_USER_LOG=USER, CU_WPF_LOG=WPF, CU_APP_LOG=os.path.join(d, "app.json"))
threading.Timer(280, lambda: (print("FAIL took too long", flush=True), os._exit(1))).start()
which = sys.argv[2:] or ["wpf", "web", "notepad", "calc"]; started = []
exe = os.path.join(d, "person.exe"); shutil.copy(sys.argv[1], exe); started.append(subprocess.Popen([exe, "user"])); time.sleep(2)
def read(path):
    time.sleep(0.3)
    for _ in range(40):
        try: return json.load(open(path, encoding="utf-8-sig"))
        except (ValueError, OSError): time.sleep(0.1)
    return {}
a = Agent(); lost = lambda: read(USER).get("lost", 0)
def in_front(what, most):
    """The user's window is in front again; `most`: how often an app may have been there for a blink."""
    global seen
    time.sleep(0.4); n = lost(); check("[person] front" in a.tool("apps")[0] and n - seen <= most and not read(USER)["name"], f"{what}: the user's window is in front ({n - seen}x away)", (read(USER), a.tool("apps")[0])); seen = n
seen = lost()
def until(app, text, seconds=30):
    end = time.time() + seconds; o = ("", True, 0)
    while time.time() < end:
        o = a.tool("state", app=app)
        if text in o[0]: break
        time.sleep(0.3)
    return o

if "wpf" in which:
    started.append(subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-WindowStyle", "Hidden", "-File", os.path.join(here, "wpf_app.ps1")]))
    act = lambda *s, **k: a.act("WPF shop", *s, **k); log = lambda: read(WPF)
    o = until("WPF shop", "Save order"); print(o[0][:2500]); in_front("WPF window opened", 2)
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
    o = act({"click": "Load price"}, {"wait_for": "Price is"}); check("Price is $37" in o[0], f"wait for a slow result ({o[2]:.0f} ms)", o)
    o = act({"click": "Name"}, {"key": "end"}, {"type": "!"}, {"key": "backspace"}, {"key": "backspace"}); check(log()["name"] == "Grace Höppe", "single keys", (o, log()["name"]))
    o = act({"click": "Save order"}); check(log()["saved"] == 1, "button", (o, log()))
    in_front("working in WPF", 2)
    b = Agent(); two = []; ts = [threading.Thread(target=lambda g=g, f=f, v=v: two.append(g.act("WPF shop", *[{"set": f, "value": v + str(i)} for i in range(5)]))) for g, f, v in ((a, "Name", "a"), (b, "Notes", "b"))]
    [t.start() for t in ts]; [t.join() for t in ts]; l = log(); check(l["name"] == "a4" and l["notes"] == "b4", "two agents in one app take turns", (two, l)); b.close()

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
    o = act({"click": "Place order"}, {"wait_for": "Order placed"}); check(log().get("submitted") and "Order placed for Grace" in o[0], f"press a button far below the fold ({o[2]:.0f} ms)", o)
    in_front("working in Edge", 3)

if "notepad" in which:
    p = os.path.join(d, "letter to Ann.txt"); open(p, "w").write("Dear Ann,\nsee you on Monday.\n")
    o = a.tool("open", app="notepad", file=p); o = until("notepad", "Monday"); print(o[0][:1500]); check("Monday" in o[0], f"a file opened in Notepad ({o[2]:.0f} ms)", o); in_front("Notepad opened", 3)
    o = a.act("notepad", {"replace": "Text", "find": "Monday", "with": "Friday"}) if "Text" in o[0] else o
    q = a.act("notepad", {"key": "ctrl+end"}, {"type": "Yours, Bob"}, {"key": "ctrl+s"}); time.sleep(1); t = open(p, encoding="utf-8").read().replace("\r", ""); check("Friday" in t and t.endswith("Yours, Bob"), f"edited, written on and saved ({o[2] + q[2]:.0f} ms)", (o, q, t))
    in_front("working in Notepad", 2); o = a.act("notepad", {"quit": True}); print(o[0][:300])

if "calc" in which:
    o = a.tool("open", app="calc"); o = until("Calculator", "Five", 15); print(o[0][:900])
    if "Five" not in o[0]: print("skipped: no Calculator here")
    else:
        in_front("Calculator opened", 3)
        o = a.act("Calculator", {"click": "Seven"}, {"click": "Multiply by"}, {"click": "Six"}, {"click": "Equals"}); check("42" in o[0], f"a sum in Calculator ({o[2]:.0f} ms)", o); in_front("working in Calculator", 1)
a.close(); [p.kill() for p in started]; print("all passed" if not client.failed else f"{client.failed} failed", flush=True); os._exit(client.failed > 0)
