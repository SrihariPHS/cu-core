#!/usr/bin/env python3
"""Two things that must not go on in silence: a batch whose cmd+n did nothing, and an app that another one brings to the front.

    sh tests/fixture/build.sh && sh tests/textedit.sh && CU_SOCK=~/.cu/dev.sock python3 tests/stops.py [question | front]

Documents are in a private copy of TextEdit, never next to real ones."""
import ctypes, glob, json, os, socket, subprocess, sys, tempfile, time
from front import Front

from finder import remove_test_folder

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/dev.sock")); failed = 0
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw")
DIR = tempfile.mkdtemp(prefix="cu-stops-test-", dir=os.path.expanduser("~")); APP = "CuTextEdit"; EDIT = ROOT + "/build/CuTextEdit.app"
def tool(name, **args):
    f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000
def act(app, *steps): return tool("act", app=app, steps=list(steps))
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:1500]), flush=True); failed += not ok
def edit(*files, clean=True):
    subprocess.run(["pkill", "-f", "CuTextEdit.app"]); time.sleep(0.4)
    for left in glob.glob(os.path.expanduser("~/Library/Containers/dev.cu-core.textedit/Data/Library/Autosave Information/Unsaved CuTextEdit *")): os.remove(left)
    if not clean: return
    subprocess.run(["open", "-g", "-F", "-a", EDIT], check=True); time.sleep(1)
def finder(): subprocess.run(["open", "-a", "Finder"]); time.sleep(0.6)
def command(down):  # the cmd key alone, which does nothing by itself
    g = Front.services; g.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p; g.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]; g.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    g.CGEventPost(0, g.CGEventCreateKeyboardEvent(None, 55, down)); time.sleep(0.05)
def text(p): return subprocess.run(["textutil", "-convert", "txt", "-stdout", p], capture_output=True, text=True).stdout if os.path.exists(p) else None

try:
    if "front" not in sys.argv:
      # Somebody asked the app to quit, and its question about an unsaved text is still open.
      edit(); finder()
      act(APP, {"key": "cmd+n"}, {"type": "an old draft"}); act(APP, {"key": "cmd+n"}, {"type": "another old draft"})
      act(APP, {"quit": True}); time.sleep(0.6); there = tool("state", app=APP)[0]
      check("(modal: answer it first)" in there, "the question about the old drafts is open", there)
      name = DIR + "/To pay"
      o = act(APP, {"key": "cmd+n"}, {"type": "Total due: 390.50\nPay by: Friday"}, {"key": "cmd+s"}, {"set": "Save As:", "value": name}, {"click": "Save"}, {"wait_gone": "Save As:"}); time.sleep(0.5)
      check(not glob.glob(name + "*"), "with a question open, an old draft is not saved as the new document", (o, [text(x) for x in glob.glob(name + "*")]))
      check(o[1] and "step 1 " in o[0] and "greyed out" in o[0] and "answer" in o[0], "the batch stops at the cmd+n that did nothing, and says why", o)
      check("(modal: answer it first)" in tool("state", app=APP)[0], "nothing was typed into the question, whose buttons a line end would press", tool("state", app=APP)[0])
      act(APP, {"click": "Cancel"}); o = act(APP, {"key": "cmd+n"}, {"type": "Total due: 390.50\nPay by: Friday"}, {"key": "cmd+s"}, {"set": "Save As:", "value": name}, {"click": "Save"}, {"wait_gone": "Save As:"}); time.sleep(0.5)
      check(not o[1] and (text(name + ".rtf") or "").strip() == "Total due: 390.50\nPay by: Friday", "once it is answered the very same batch works", o)
      # What only does nothing goes on, as before.
      o = act(APP, {"key": "right"}, {"key": "cmd+x"}, {"type": " paid"}); check(not o[1] and "greyed out" in o[0] and "paid" in tool("state", app=APP)[0], "a cut with nothing chosen is said, and the rest goes on", o)

    if "question" not in sys.argv:
      # A link in one app opens another one, which comes to the front.
      page = DIR + "/page.txt"; open(page, "w").write("opened by the other app")
      subprocess.run(["pkill", "-x", "CuFixture"]); time.sleep(0.4)
      subprocess.run(["open", "-g", "--env", "CU_FIXTURE_LOG=" + DIR + "/log.json", "--env", "CU_ELSEWHERE=" + page, "--env", "CU_ELSEWHERE_APP=" + EDIT, ROOT + "/build/CuFixture.app"], check=True); time.sleep(1.5)
      trap = DIR + "/trap"; open(trap, "w").write("traps"); subprocess.run(["open", "-g", "-a", ROOT + "/build/CuFixture.app", trap]); time.sleep(0.8)
      for how in ("runs already", "has to start"):
          edit(clean=how == "runs already"); finder()
          with Front() as seen:
              o = act("CuFixture", {"window": "Traps"}, {"click": "Open Elsewhere"}); time.sleep(4)
              last = seen.now() == seen.user
          opened = "opened by the other app" in tool("state", app=APP)[0]
          check(opened and last and seen.away <= 30, f"the user's app has the front again at once when a click opens another one that {how} (away for {seen.away * 10} ms)", (opened, last, seen.who, o))
      # Pressed cmd just now, as for cmd+tab: whatever comes up is what the user went to.
      edit(); finder(); act("CuFixture", {"window": "Traps"}, {"click": "Open Elsewhere"}); time.sleep(2.5)
      subprocess.run(["open", "-a", "Finder"]); time.sleep(0.5)
      command(True); act("CuFixture", {"window": "Traps"}, {"click": "Open Elsewhere"}); command(False); time.sleep(0.8); now = Front()
      check("TextEdit" in now.name(now.now()), "an app that comes up as the user presses cmd stays, also one that had the keys before", now.name(now.now()))
      # What the user, or a program of theirs, opens later is theirs.
      act("CuFixture", {"click": "Start over"}); time.sleep(3.5); subprocess.run(["open", "-a", EDIT]); time.sleep(1); now = Front(); check("TextEdit" in now.name(now.now()), "an app opened later stays in front", now.name(now.now()))
finally:
    edit(clean=False); subprocess.run(["pkill", "-x", "CuFixture"]); subprocess.run(["open", "-a", "Finder"]); remove_test_folder(DIR)
print("FAILED" if failed else "all good"); sys.exit(bool(failed))
