#!/usr/bin/env python3
"""A web page in Chrome (its own profile, behind Finder), judged by what the page's own events saw.

    CU_SOCK=~/.cu/dev.sock python3 tests/web.py
"""
import json, os, re, shutil, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); _ = socket.create_server(("127.0.0.1", 0)); PORT = str(_.getsockname()[1]); _.close()  # one of its own: with a fixed one two runs side by side talk to each other's page
D = tempfile.mkdtemp(prefix="cu-web-"); LOG = D + "/log.json"; CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if not os.path.exists(CHROME): print("skipped: no Chrome"); sys.exit()
s = socket.socket(socket.AF_UNIX); s.connect(os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))); f = s.makefile("rw"); n = failed = 0
def tool(name, meta=None, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args, **({"_meta": {"cu": meta}} if meta else {})}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]
    return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def log(): time.sleep(0.2); return json.load(open(LOG))
def front(): return next((l.split(" [")[0] for l in tool("apps")[0].splitlines() if l.endswith(" front")), "?")
def switch_off(pid):
    from ctypes import CDLL, c_void_p, c_int, c_char_p, c_uint32
    ax = CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"); cf = CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ax.AXUIElementCreateApplication.restype = cf.CFStringCreateWithCString.restype = c_void_p; ax.AXUIElementCreateApplication.argtypes = [c_int]
    cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]; ax.AXUIElementSetAttributeValue.argtypes = [c_void_p] * 3
    if not ax.AXIsProcessTrusted(): return False
    ax.AXUIElementSetAttributeValue(ax.AXUIElementCreateApplication(pid), cf.CFStringCreateWithCString(None, b"AXEnhancedUserInterface", 0x08000100), c_void_p.in_dll(cf, "kCFBooleanFalse"))
    return True
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900])); failed += not ok

server = subprocess.Popen([sys.executable, ROOT + "/tests/web/serve.py", PORT, LOG], stderr=subprocess.DEVNULL); time.sleep(0.5)
page = subprocess.Popen([CHROME, f"--user-data-dir={D}/profile", "--no-first-run", "--no-default-browser-check", "--new-window", f"http://127.0.0.1:{PORT}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def act(*steps, meta=None): return tool("act", meta, app=str(page.pid), steps=list(steps))
try:
    # Read once while its window can be seen: a page that is hidden before anybody has read it stays unknown (a known fault, also in 3.1).
    time.sleep(3); tool("state", app=str(page.pid)); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
    o = act({"wait_for": "Order form"}, {"set": "Name", "value": "Grace"}, {"click": "Email"}, {"type": "g@example.com"}, {"click": "Gift wrap"}, {"click": "Fast"}, {"set": "Comments", "value": "leave at door"})
    d = log(); check((d.get("name"), d.get("email"), d.get("gift"), d.get("speed"), d.get("comments")) == ("Grace", "g@example.com", True, "fast", "leave at door"), f"fill in a form in one batch ({o[2]:.0f} ms)", (o, d))
    o = act({"set": "Country", "value": "Brazil"}); check(log().get("country") == "Brazil", f"set a drop-down ({o[2]:.0f} ms)", o)
    o = act({"click": "Country"}, {"click": "Japan"}); check(not o[1] and log().get("country") == "Japan", f"open a drop-down and click an option ({o[2]:.0f} ms)", (o, log().get("country")))
    a = act({"click": "Country"}); o = act({"click": "Australia"}); check(not o[1] and log().get("country") == "Australia", f"the same in two calls ({o[2]:.0f} ms)", (a, o, log().get("country")))
    a = act({"click": "Country"}); i = re.search(r"(e\d+) MenuItem \"Brazil\"", a[0]); o = act({"click": i and i.group(1)}); check(not o[1] and log().get("country") == "Brazil", "and by id", (a, o))
    for said, want in (("2027-03-14", "2027-03-14"), ("9 November 2026", "2026-11-09")):
        o = act({"set": "Delivery day", "value": said}); check(not o[1] and log().get("day") == want, f"set a date: {said} ({o[2]:.0f} ms)", (o, log().get("day")))
    for said, want in (("14:30", "14:30"), ("9:05 am", "09:05")):
        o = act({"set": "Delivery time", "value": said}); check(not o[1] and log().get("at") == want, f"set a time: {said}", (o, log().get("at")))
    o = act({"set": "Delivery day", "value": "soon"}); check(o[1] and "2027-03-14" in o[0], "what is no date is an error that shows how to write one", o)
    o = act({"click": "Day Delivery day"}, {"type": "21"}); check(log().get("day") == "2026-11-21", "click the day and type over it", (o, log().get("day")))
    o = act({"set": "Water, February", "value": "31"}); t = tool("state", app=str(page.pid))[0]; check(log().get("bill") == "2=31" and 'Row[r3] "Gas | 7 | 7 | 9"' in t and 'Row[r1] " | January | February | March"' in t, "a box in a table of the page, known by its row and column, and saved", (o, log().get("bill"), [l for l in t.splitlines() if "Gas" in l or "Water" in l or "January" in l]))
    o = act({"click": "Add a candle"}, {"click": "Add a candle"}, {"click": "Add a candle"}); check(log().get("candles") == 3, "press a button three times that the page draws anew each time", (o, log().get("candles")))
    o = act({"click": "Add a candle", "times": 4}); check(log().get("candles") == 7, f"and four times in one step ({o[2]:.0f} ms)", (o, log().get("candles")))
    o = act({"click": "Load price"}, {"wait_for": "Price is"}, {"click": "Place order"}, {"wait_for": "Order placed"}); check(not o[1] and log().get("submitted"), "wait for a slow answer, then send", o)
    o = act({"set": "Seats", "value": 7}); check(not o[1] and log().get("seats") == "7", f"a number field ({o[2]:.0f} ms)", (o, log().get("seats")))
    o = act({"set": "Seats", "value": "many"}); check(o[1] and log().get("seats") == "7", "takes nothing else", (o, log().get("seats")))
    o = act({"set": "Comments", "value": "red and red"}, {"replace": "Comments", "find": "red", "with": "blue", "all": True}); check(not o[1] and log().get("comments") == "blue and blue", f"replace in a text box ({o[2]:.0f} ms)", (o, log().get("comments")))
    o = act({"click": "Name"}, {"key": "cmd+a"}, {"type": "Zoë 🎉"}); check(log().get("name") == "Zoë 🎉", "emoji typed as keys", (o, log().get("name")))
    o = act({"click": "Seat 640"}, {"expect": "Seat 641"}); check(not o[1] and log().get("seat") == 640, f"one of 700 buttons side by side ({o[2]:.0f} ms)", (o, log().get("seat")))
    away = []; watching = [True]
    def look():
        while watching[0]: away.append(subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()); time.sleep(0.05)
    import threading; t = threading.Thread(target=look); t.start()
    o = act({"click": "Ask me"}, {"wait_for": "Really?"}, {"click": "OK"}, {"wait_gone": "Really?"}); time.sleep(0.5); watching[0] = False; t.join()
    check(not o[1] and log().get("asked") is True, f"a question of the page is answered ({o[2]:.0f} ms)", (o, log().get("asked")))
    check(front() == "Finder" and sum(a != away[0] for a in away) <= 3, f"without Chrome in front ({sum(a != away[0] for a in away)} of {len(away)} looks)", away)
    # A list of commands that is searched: the keys stay in the text, an option is lit up.
    NO = {"stop_before": "^(archive|remove)"}
    o = act({"click": "Find a command"}, {"type": "a"}, {"key": "down"}, {"key": "return"}, meta=NO); check(o[1] and "Archive" in o[0] and "yes" in o[0] and not log().get("command"), "Return on a command that needs a yes is held", (o, log().get("command")))
    o = act({"click": "Remove project"}, meta=NO); check(o[1] and "yes" in o[0] and not log().get("command"), "and a click on one", (o, log().get("command")))
    o = act({"click": "Find a command"}, {"key": "home"}, {"key": "up"}, {"key": "return"}, meta=NO); check(not o[1] and log().get("command") == "Add project", "another command goes through", (o, log().get("command")))
    o = act({"drag": "Red card", "to": "Tray"}); check(o[1] and "foreground:true" in o[0] and not log().get("tray"), "a card that cannot be carried from behind is an error that says how to", o)
    open(D + "/cat.png", "w").write("a picture"); open(D + "/dog.png", "w").write("another")
    o = act({"click": "Photo"}, {"wait_for": "Cancel"}, {"key": "cmd+shift+g"}, {"type": D + "/cat.png"}, {"key": "return"}, {"wait": 400}, {"click": "Open"}, {"wait_for": "cat.png"})
    act({"click": "Photo"}, {"wait_for": "Cancel"}, {"click": "Cancel"}); time.sleep(3); o2 = act({"click": "Photo"}, {"wait_for": "Cancel"}); act({"click": "Cancel"})
    check(o2[2] < 3000, f"the file window is seen when it is there ({o2[2]:.0f} ms)", o2)
    check(not o[1] and log().get("photo") == "cat.png", f"choose a file to upload ({o[2]:.0f} ms)", (o, log().get("photo")))
    check(front() == "Finder", "Finder stayed in front", front())
    o = tool("act", app=str(page.pid), foreground=True, steps=[{"drag": "Red card", "to": "Tray"}]); check(not o[1] and log().get("tray") and "Red card" in o[0], f"carried in front, with the real pointer ({o[2]:.0f} ms)", (o, log()))
    check(front() == "Finder", "and Finder is back in front", front())
    # A page longer than can be read whole.
    act({"click": "Make it long"}, {"wait": 500})
    o = act({"click": "Use item 3950"}, {"wait_for": "was used"}); check(not o[1] and log().get("used") == "u3950", f"a button far down a long page ({o[2]:.0f} ms)", (o, log().get("used")))
    o = act({"set": "Hint far down", "value": "one"}, {"set": "Caption far down", "value": "two"}); d = log(); check((d.get("far"), d.get("far2")) == ("one", "two") and '"two"' in o[0], f"boxes known by a hint and by the words before them ({o[2]:.0f} ms)", (o, d.get("far"), d.get("far2")))
    o = act({"click": "Drop it"}); check(o[1] and "fits" in o[0] and log().get("used") == "u3950", "one name for many buttons is asked about, in view or not", o)
    o = act({"wait_gone": "Use item 200", "timeout": 1}); check(o[1] and "is still" in o[0], "out of view is not gone", o)
    o = tool("state", app=str(page.pid), find="Item 1250"); check("Use item 1250" in o[0], f"find looks through all of it ({o[2]:.0f} ms)", o)
    o = tool("state", app=str(page.pid), find="Water"); check(re.search(r'e\d+ TextField\[r2,c4\] "Water, March"', o[0]), "a row found out of view keeps its last box and column", o)
    # Another program (a window manager, another agent's tool) switches the page's accessibility off again.
    if switch_off(page.pid):
        time.sleep(4); o = tool("state", app=str(page.pid)); check(not o[1] and "Hint far down" in o[0], f"the page is found again after another program hid it ({o[2]:.0f} ms)", o[0][:300])
        o = tool("state", app=str(page.pid), find="Order form"); check(not o[1] and "Order form" in o[0], "and the heading out of view can be found again", o)
        switch_off(page.pid)
        o = act({"wait_gone": "Order form", "timeout": 1}); check(o[1] and ("cannot be read" in o[0] or "is still" in o[0]), "a page that cannot be read has not gone away", o)
finally:
    page.terminate(); server.terminate(); page.wait(10); time.sleep(0.5); shutil.rmtree(D, ignore_errors=True)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
