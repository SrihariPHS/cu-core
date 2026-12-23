#!/usr/bin/env python3
"""A web page in Chrome (its own profile, behind Finder), judged by what the page's own events saw.

    CU_SOCK=~/.cu/dev.sock python3 tests/web.py
"""
import json, os, re, shutil, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); PORT = "8917"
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
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900])); failed += not ok

server = subprocess.Popen([sys.executable, ROOT + "/tests/web/serve.py", PORT, LOG], stderr=subprocess.DEVNULL); time.sleep(0.5)
page = subprocess.Popen([CHROME, f"--user-data-dir={D}/profile", "--no-first-run", "--no-default-browser-check", "--new-window", f"http://127.0.0.1:{PORT}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def act(*steps, meta=None): return tool("act", meta, app=str(page.pid), steps=list(steps))
try:
    time.sleep(3); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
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
    o = act({"click": "Load price"}, {"wait_for": "Price is"}, {"click": "Place order"}, {"wait_for": "Order placed"}); check(not o[1] and log().get("submitted"), "wait for a slow answer, then send", o)
    # A list of commands that is searched: the keys stay in the text, an option is lit up.
    NO = {"stop_before": "^(archive|remove)"}
    o = act({"click": "Find a command"}, {"type": "a"}, {"key": "down"}, {"key": "return"}, meta=NO); check(o[1] and "Archive" in o[0] and "yes" in o[0] and not log().get("command"), "Return on a command that needs a yes is held", (o, log().get("command")))
    o = act({"click": "Remove project"}, meta=NO); check(o[1] and "yes" in o[0] and not log().get("command"), "and a click on one", (o, log().get("command")))
    o = act({"click": "Find a command"}, {"key": "home"}, {"key": "up"}, {"key": "return"}, meta=NO); check(not o[1] and log().get("command") == "Add project", "another command goes through", (o, log().get("command")))
    o = act({"drag": "Red card", "to": "Tray"}); check(o[1] and "foreground:true" in o[0] and not log().get("tray"), "a card that cannot be carried from behind is an error that says how to", o)
    check(front() == "Finder", "Finder stayed in front", front())
    o = tool("act", app=str(page.pid), foreground=True, steps=[{"drag": "Red card", "to": "Tray"}]); check(not o[1] and log().get("tray") and "Red card" in o[0], f"carried in front, with the real pointer ({o[2]:.0f} ms)", (o, log()))
    check(front() == "Finder", "and Finder is back in front", front())
finally:
    page.terminate(); server.terminate(); page.wait(10); time.sleep(0.5); shutil.rmtree(D, ignore_errors=True)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
