#!/usr/bin/env python3
"""The shared behaviour in apps the engine knows nothing about: other ways to build documents and controls, no English in the
menus. Nothing here may be fixed for one app: what fails is missing for all of them.

    CU_SOCK=~/.cu/dev.sock python3 tests/strange.py [documents|homemade|lists|web]
"""
import json, os, re, shutil, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D = tempfile.mkdtemp(prefix="cu-strange-"); _ = socket.create_server(("127.0.0.1", 0)); PORT = str(_.getsockname()[1]); _.close()  # one of its own: with a fixed one two runs side by side talk to each other's page
s = socket.socket(socket.AF_UNIX); s.connect(os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock"))); f = s.makefile("rw"); n = failed = 0
def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:1100]), flush=True); failed += not ok
def front(): return subprocess.run(["lsappinfo", "info", "-only", "name", subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()], capture_output=True, text=True).stdout

class App:
    def __init__(self, kind, **env):
        self.log_at = f"{D}/{kind}.json"
        self.p = subprocess.Popen([ROOT + "/build/CuStrange.app/Contents/MacOS/CuStrange", "-ApplePersistenceIgnoreState", "YES"], env={**os.environ, "CU_STRANGE": kind, "CU_FIXTURE_LOG": self.log_at, **env}, stderr=subprocess.DEVNULL)
        time.sleep(1.2); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.6); self.id = str(self.p.pid)
    def act(self, *steps, **k): return tool("act", app=self.id, steps=list(steps), **k)
    def state(self, **k): return tool("state", app=self.id, **k)[0]
    def log(self, key): time.sleep(0.15); return json.load(open(self.log_at)).get(key)
    def end(self): self.p.kill(); self.p.wait()

def closing(kind, throw):
    """Text that was just written is a change, whatever wrote it and however the window is closed."""
    a = App(kind)
    try:
        ways = {"typed": lambda i: [{"type": f"note {i}"}], "set": lambda i: [{"set": "Text", "value": f"note {i}"}], "long": lambda i: [{"type": f"note {i} " * 60}],
                "replaced": lambda i: [{"type": "old text"}, {"replace": "Text", "find": "old", "with": "new"}]}
        ends = {"a shortcut": {"key": "cmd+w"}, "the menu": {"menu": "Ablage > Fenster zumachen"}, "its button": {"click": "close window"}}
        for by, step in ends.items():
            for way, write in ways.items():
                lost, how = 0, []
                for i in range(3):
                    before = a.log("closed") or 0; o = a.act({"key": "cmd+n"}, *write(i), step); time.sleep(0.2)
                    asked = "# sheet" in a.state(); now = a.log("closed") or 0
                    if not asked or now != before: lost += 1; how.append((i, "asked" if asked else "not asked", before, now, o[0][:300], a.state()[:300]))
                    # Closed only now, and known to be before the next one starts: a busy Mac can take a while.
                    if asked:
                        o2 = a.act({"click": throw}, {"wait_gone": throw}); lost += o2[1]; end = time.time() + 3
                        while (a.log("closed") or 0) == now and time.time() < end: time.sleep(0.05)
                check(lost == 0, f"{kind}: {way} text, closed with {by}, is asked about", (lost, "of 3 lost", how, o))
        if kind == "documents":
            o = a.act({"key": "cmd+n"}, {"type": "kept text"}, {"key": "cmd+s"}, {"set": "Save As:", "value": D + "/kept"}, {"click": "Save"}); time.sleep(0.5)
            got = [open(D + "/" + x).read() for x in os.listdir(D) if x.startswith("kept")]; check(got == ["kept text"], f"{kind}: saved into a folder in one batch ({o[2]:.0f} ms)", (o, got))
            o = a.act({"type": " and more"}, {"key": "cmd+s"}, {"wait": 300}); got = [open(D + "/" + x).read() for x in os.listdir(D) if x.startswith("kept")]; check(got and "and more" in got[0], f"{kind}: saved again", (o, got))
            a.act({"key": "cmd+n"}, {"type": "body"}); id = re.search(r"(e\d+) TextArea", a.state())[1]; a.act({"key": "cmd+w"}, {"wait_for": "Save As:"}); o = a.act({"click": id}, {"type": "stray"}); s = a.state()
            check(o[1] and "nothing was" in o[0] and "Save As:" in s and "stray" not in s, f"{kind}: with a dialog over the text, what is meant for the text does not end up in the dialog", (o, s)); a.act({"click": throw}, {"wait": 150})
            late = []
            for i in range(6):  # their questions stay open, and the menus are greyed out while nobody has the keys
                a.act({"key": "cmd+n"}, {"type": f"note {i}"}); time.sleep(i % 3 * 0.45); o = a.act({"menu": "Ablage > Fenster zumachen"})
                if o[1] or "# sheet" not in o[0]: late.append(o)
            check(not late, f"{kind}: closed by the menu after a pause, with more and more questions open", late)
            o = a.act({"key": "cmd+n"}, {"type": "unsaved"}, {"quit": True}); time.sleep(0.5); check(a.p.poll() is None, f"{kind}: quitting asks too", o)
        check("Finder" in front(), f"{kind}: Finder stayed in front", front())
    finally: a.end()

def lists():
    a = App("lists")
    try:
        def step(what, key, want, *steps, **k):
            o = a.act(*steps, **k); got = a.log(key); check(not o[1] and got == want, f"lists: {what} ({o[2]:.0f} ms)", (o, got))
        out = a.state(); check('"Heat"' in out and '"Finish"' in out and "Row" in out, "lists: everything has a name", out)
        rows = [f"part {(i * 2654435761) % 4001} of {['mill', 'loom', 'kiln', 'forge'][i % 4]}" for i in range(4000)]
        for i in (5, 1500, 2500, 3990): step(f"row {i} of a list in no order, with gaps", "row", rows[i], {"click": rows[i]})
        o = a.act({"click": "part 99999 of mill"}); check(o[1] and a.log("row") == rows[3990], f"lists: a row that is not there is an error ({o[2]:.0f} ms)", o)
        o = a.act({"wait_gone": rows[2222], "timeout": 1}); check(o[1], "lists: a row out of view is not gone", o)
        step("a branch is opened and a leaf chosen", "leaf", "Copper", {"set": "Metals", "value": True}, {"click": "Copper"})
        step("a segment", "segment", "Middle", {"click": "Middle"})
        step("a drop-down", "popup", "Gloss", {"set": "Finish", "value": "Gloss"})
        step("a combo box, to something it does not list", "combo", "Cork", {"set": "Material", "value": "Cork"}, {"key": "return"})
        step("a combo box, by its list", "combo", "Stone", {"set": "Material", "value": "Stone"}, {"key": "return"})
        step("a date", "date", "2027-03-14", {"set": "Due", "value": "2027-03-14"})
        step("a switch", "switch", True, {"set": "Express", "value": True}); step("and it stays on", "switch", True, {"set": "Express", "value": True})
        step("a slider", "slider", 140, {"set": "Heat", "value": 140})
        step("a field", "field", "Zoë 🎉", {"set": "Maker", "value": "Zoë 🎉"}); step("a field typed into", "field", "Ada", {"click": "Maker"}, {"key": "cmd+a"}, {"type": "Ada"})
        step("a hidden field", "secret", "s3cret!", {"click": "Passphrase"}, {"type": "s3cret!"})
        step("a search field", "search", "kiln", {"set": "Suche", "value": "kiln"})
        step("a button in a popover", "inside", 1, {"click": "Mehr"}, {"click": "Im Popover"}); a.act({"key": "escape"})
        step("a button that only a mouse can press", "painted", 1, {"click": "Painted knob"}); step("once per press", "painted", 3, {"click": "Painted knob", "times": 2})
        check("Finder" in front(), "lists: Finder stayed in front", front())
        o = a.act({"quit": True}); time.sleep(0.4); check(a.p.poll() is not None, f"lists: quit in an app without an English menu ({o[2]:.0f} ms)", o)
    finally: a.end()

def web():
    log = D + "/page.json"; server = subprocess.Popen([sys.executable, ROOT + "/tests/web/serve.py", PORT, log], stderr=subprocess.DEVNULL); time.sleep(0.4)
    a = App("web", CU_PAGE=f"http://127.0.0.1:{PORT}/")
    def page(): time.sleep(0.25); return json.load(open(log)) if os.path.exists(log) else {}
    try:
        def step(what, key, want, *steps, **k):
            o = a.act(*steps, **k); got = page().get(key); check(not o[1] and got == want, f"web: {what} ({o[2]:.0f} ms)", (o, got))
        o = a.act({"wait_for": "Order form"}, {"set": "Name", "value": "Grace"}, {"click": "Email"}, {"type": "g@example.com"}, {"click": "Gift wrap"}, {"click": "Fast"}, {"set": "Comments", "value": "leave at door"}); d = page()
        check((d.get("name"), d.get("email"), d.get("gift"), d.get("speed"), d.get("comments")) == ("Grace", "g@example.com", True, "fast", "leave at door"), f"web: a form in one batch ({o[2]:.0f} ms)", (o, d))
        step("a drop-down", "country", "Brazil", {"set": "Country", "value": "Brazil"})
        step("a number field", "seats", "7", {"set": "Seats", "value": 7})
        step("a date", "day", "2027-03-14", {"set": "Delivery day", "value": "2027-03-14"}); step("a time", "at", "14:30", {"set": "Delivery time", "value": "14:30"})
        step("replace in a text box", "comments", "blue and blue", {"set": "Comments", "value": "red and red"}, {"replace": "Comments", "find": "red", "with": "blue", "all": True})
        # The Mac makes the first letter of a sentence a capital when the caret leaves the word, long after it was typed.
        for what, box, key in (("a box", "Comments", "comments"), ("one line", "Name", "name"), ("formatted text", "Rich note", "rich")):
            step(f"one word typed into {what}, and left", key, "garden", {"set": box, "value": ""}, {"click": box}, {"type": "garden"}, {"wait": 700}, {"click": "Email"})
        step("replace in formatted text", "rich", "blue by the red", {"set": "Rich note", "value": "red by the red"}, {"replace": "Rich note", "find": "red", "with": "blue"}, {"wait": 700}, {"click": "Email"})
        step("typed over, with emoji", "name", "Zoë 🎉", {"click": "Name"}, {"key": "cmd+a"}, {"type": "Zoë 🎉"})
        step("one of 700 buttons side by side", "seat", 640, {"click": "Seat 640"})
        # This page saves a box when it is left, and nothing here leaves it.
        step("a box in a table of the page, known by row and column, and saved", "bill", "2=31", {"set": "Water, February", "value": "31"})
        step("and one that is typed into", "bill", "3=44", {"set": "Water, March", "value": ""}, {"type": "44", "into": "Water, March"})
        step("a row with a button in the middle", "parcel", "opened", {"double_click": "Parcel"})
        step("a branch of a tree is opened by a click", "branch", True, {"click": "Metals"})
        step("and what is in it is clicked", "leaf", "Copper", {"click": "Copper"})
        step("a button the page draws anew at every press", "candles", 3, *[{"click": "Add a candle"}] * 3)
        step("wait for a slow answer, then send", "submitted", True, {"click": "Load price"}, {"wait_for": "Price is"}, {"click": "Place order"}, {"wait_for": "Order placed"})
        check("Finder" in front(), "web: Finder stayed in front", front())
    finally: a.end(); server.terminate()

parts = {"documents": lambda: closing("documents", "Delete"), "homemade": lambda: closing("homemade", "Wegwerfen"), "lists": lists, "web": web}
try:
    for p in sys.argv[1:] or parts: parts[p]()
finally: shutil.rmtree(D, ignore_errors=True)
print("all passed" if not failed else f"{failed} failed"); sys.exit(failed > 0)
