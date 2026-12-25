"""Not a test: asks Windows how it behaves. python tests/probe.py win_app.exe edge|wpf|winforms"""
import ctypes, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time
sys.stdout.reconfigure(encoding="utf-8")
import comtypes.client; from ctypes import wintypes as T
comtypes.client.GetModule("UIAutomationCore.dll"); from comtypes.gen import UIAutomationClient as U
here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); os.environ["CU_USER_LOG"] = d + "\\user.json"; kind = sys.argv[2]
u = ctypes.WinDLL("user32"); u.GetForegroundWindow.restype = u.GetWindow.restype = T.HWND; k32 = ctypes.WinDLL("kernel32")
u.PostMessageW.argtypes = u.SendMessageW.argtypes = [T.HWND, T.UINT, T.WPARAM, T.LPARAM]; u.SetFocus.argtypes = u.IsWindow.argtypes = [T.HWND]; u.GetWindowThreadProcessId.argtypes = [T.HWND, ctypes.c_void_p]
C = lambda i, k, n, **o: dict(id=i, kind=k, name=n, style=2, on="input", gap=False, after=0, value=o.pop("value", ""), **o)
spec = dict(seed=5, mood="calm", controls=[C(0, "check", "Amber", value=False), C(1, "toggle", "Birch", value=False), C(2, "text", "Cedar", value="old"), {**C(3, "text", "Delta"), "on": "change"}, C(4, "rich", "Ember"), C(5, "area", "Fjord"),
    C(6, "date", "Grove", value="2026-05-04"), C(7, "number", "Hazel", value="2", min=0, max=20, step=1), C(8, "range", "Iris", value="2", min=0, max=20, step=1), C(9, "select", "Jade", options=["Java", "Python"], value="Java"),
    C(10, "radio", "Kelp", options=["Small", "Large"], value="Small"), C(11, "list", "Lilac", options=["Red", "Blue"]), C(12, "tabs", "Maple", options=["Yes", "No"], value="Yes"), C(13, "fold", "North", value=False),
    C(14, "cells", "Ocean", rows=["Pearl", "River"], cols=["January", "March"], value={"Pearl, January": "1", "Pearl, March": "2", "River, January": "3", "River, March": "4"}), C(15, "menu", "Stone", options=["10", "100"]), C(16, "count", "Tulip", value=0)])
state = {}; html = open(os.path.join(here, "..", "..", "tests", "fuzz", "page.html"), "rb").read()
class H(http.server.BaseHTTPRequestHandler):
    def out(self, b, t): self.send_response(200); self.send_header("Content-Type", t); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.out(json.dumps(spec).encode(), "application/json") if self.path.startswith("/spec") else self.out(html, "text/html")
    def do_POST(self): state.update(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["state"]); self.out(b"{}", "application/json")
    def log_message(self, *a): pass
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 8941), H).serve_forever, daemon=True).start()
mine = d + "\\person.exe"; shutil.copy(sys.argv[1], mine)
if kind == "edge":
    edge = next(p for p in (os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe") for v in ("%ProgramFiles(x86)%", "%ProgramFiles%")) if os.path.exists(p)); subprocess.Popen([edge, f"--user-data-dir={d}\\edge", "--no-first-run", "--new-window", "http://127.0.0.1:8941/"])
else: subprocess.run([sys.executable, here + "\\winfuzz.py", sys.argv[1], "build", d + "\\fa.exe"], check=True); subprocess.Popen([d + "\\fa.exe", kind, "8941"])
time.sleep(8 if kind == "edge" else 4); subprocess.Popen([mine, "user"]); time.sleep(2)
uia = comtypes.client.CreateObject("{e22ad333-b25f-460c-83d0-0581107395c9}", interface=U.IUIAutomation2); uia.AutoSetFocus = False; walk = uia.ControlViewWalker
names = {v: k[4:-13] for k, v in vars(U).items() if k.endswith("ControlTypeId")}; pats = {k[4:-9]: v for k, v in vars(U).items() if k.endswith("PatternId") and k != "UIA_LegacyIAccessiblePatternId"}
front = lambda: u.GetForegroundWindow(); me = front(); lost = lambda: json.load(open(os.environ["CU_USER_LOG"]))["lost"]
print("person in front:", ctypes.create_unicode_buffer(99), me, "lost", lost())
found = []; u.EnumWindows(ctypes.WINFUNCTYPE(T.BOOL, T.HWND, T.LPARAM)(lambda h, l: found.append(h) or True), 0)
def text(h): b = ctypes.create_unicode_buffer(300); u.GetWindowTextW(T.HWND(h), b, 300); return b.value
top = next(h for h in found if text(h).startswith("Fuzz") and u.IsWindowVisible(T.HWND(h))); print("app:", text(top))
def pat(e, n):
    p = e.GetCurrentPattern(getattr(U, f"UIA_{n}PatternId"))
    return p.QueryInterface(getattr(U, f"IUIAutomation{n}Pattern")) if p else None
def say(e):
    v = pat(e, "Value"); r = e.CurrentBoundingRectangle
    return f"{names.get(e.CurrentControlType)} {e.CurrentName!r} class={e.CurrentClassName!r} id={e.CurrentAutomationId!r} hwnd={e.CurrentNativeWindowHandle} {'value=' + repr(v.CurrentValue) + (' readonly' if v.CurrentIsReadOnly else '') if v else ''} [{' '.join(k for k, i in pats.items() if e.GetCurrentPattern(i))}] {'focusable' if e.CurrentIsKeyboardFocusable else ''} {'FOCUS' if e.CurrentHasKeyboardFocus else ''} {'off' if e.CurrentIsOffscreen else ''} {r.left},{r.top} {r.right - r.left}x{r.bottom - r.top}"
def tree(e, n=0, most=[0]):
    most[0] += 1
    if most[0] > 330: return
    try: print("  " * n + say(e))
    except Exception as x: print("  " * n + "?", x)
    c = walk.GetFirstChildElement(e)
    while c: tree(c, n + 1); c = walk.GetNextSiblingElement(c)
for _ in range(20):
    try: root = uia.ElementFromHandle(top); break
    except Exception as x: print("not yet:", x); time.sleep(.5)
time.sleep(2 if kind == "edge" else 0); root = uia.ElementFromHandle(top); tree(root)
def get(name, *types):
    c = uia.CreatePropertyCondition(U.UIA_NamePropertyId, name); a = root.FindAll(U.TreeScope_Descendants, c); al = [a.GetElement(i) for i in range(a.Length)]
    return next((e for t in types for e in al if names.get(e.CurrentControlType) == t), al[0] if al else None)
last = lost()
def then(what, f, i=None):
    """Do it; say what the app knows now, and if the front was lost."""
    global last
    try: r = f()
    except Exception as x: r = repr(x)[:150]
    time.sleep(.6); n = lost(); print(f"* {what}: -> {r}; app knows {state.get(str(i))!r}; front {'kept' if front() == me and n == last else f'LOST {n - last}x now ' + text(front())}", flush=True); last = n
    if front() != me: u.SetForegroundWindow(T.HWND(me)); time.sleep(.3); last = lost()
mythread = k32.GetCurrentThreadId(); there = u.GetWindowThreadProcessId(top, None)
def give(h):
    a = u.AttachThreadInput(mythread, there, True); r = u.SetFocus(h); u.AttachThreadInput(mythread, there, False); return a, r
class G(ctypes.Structure): _fields_ = [("cb", T.DWORD), ("flags", T.DWORD)] + [(n, T.HWND) for n in "active focus capture menu move caret".split()] + [("r", T.RECT)]
def gui(): g = G(cb=ctypes.sizeof(G)); u.GetGUIThreadInfo(there, ctypes.byref(g)); return f"active {g.active} focus {g.focus} (top {top})"
def chars(h, s): [u.PostMessageW(h, 0x102, ord(c), 1) for c in s]
def key(h, vk): s = u.MapVirtualKeyW(vk, 0); u.PostMessageW(h, 0x100, vk, 1 | s << 16); u.PostMessageW(h, 0x101, vk, 1 | s << 16 | 0xC0000000)
def click(e, h=None):
    r = e.CurrentBoundingRectangle; p = T.POINT((r.left + min(r.right, r.left + 40)) // 2, (r.top + r.bottom) // 2); h = h or top
    while True:
        q = T.POINT(p.x, p.y); u.ScreenToClient(T.HWND(h), ctypes.byref(q)); u.ChildWindowFromPointEx.restype = T.HWND; c = u.ChildWindowFromPointEx(T.HWND(h), q, 7)
        if not c or c == h: break
        h = c
    l = q.y << 16 | q.x; u.PostMessageW(h, 0x200, 0, l); u.PostMessageW(h, 0x201, 1, l); u.PostMessageW(h, 0x202, 0, l); return h == top
lock = lambda: print("  lock", u.LockSetForegroundWindow(1), end=" ")
def then2(what, f, i=None): lock(); then(what, f, i); u.LockSetForegroundWindow(2)
def popups(): r = []; u.EnumWindows(ctypes.WINFUNCTYPE(T.BOOL, T.HWND, T.LPARAM)(lambda h, l: r.append(h) or True), 0); return [h for h in r if u.IsWindowVisible(T.HWND(h)) and u.GetWindowThreadProcessId(T.HWND(h), None) == there and h != top]
def options(e, raw=False):
    q = uia.CreateCacheRequest(); q.TreeFilter = uia.RawViewCondition if raw else uia.ControlViewCondition; q.AutomationElementMode = 1
    a = e.FindAllBuildCache(U.TreeScope_Descendants, uia.CreateOrCondition(uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_ListItemControlTypeId), uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_MenuItemControlTypeId)), q)
    return [a.GetElement(i) for i in range(a.Length)]
def listed(l): return [(e.CurrentName, "off" if e.CurrentIsOffscreen else "", e.CurrentBoundingRectangle.right - e.CurrentBoundingRectangle.left) for e in l]
def state_of(e): p = pat(e, "ExpandCollapse"); return p.CurrentExpandCollapseState if p else None
def watch(e, seconds=1.6):
    """What an opened list shows as time goes by."""
    t = time.time(); was = None
    while time.time() - t < seconds:
        try: now = (state_of(e), listed(options(e)), len(popups()), front() == me)
        except Exception as x: now = repr(x)[:80]
        if now != was: print(f"    {1000 * (time.time() - t):5.0f} ms", now, flush=True); was = now
        time.sleep(.03)
focus = lambda e: (pat(e, "LegacyIAccessible").Select(1), time.sleep(.2), bool(e.CurrentHasKeyboardFocus))
if kind == "edge":
    s = lambda: get("Jade", "ComboBox")
    print("closed:", listed(options(s())), "raw:", listed(options(s(), True)))
    acc = pat(s(), "LegacyIAccessible").GetIAccessible(); print("as MSAA:", acc and acc.accChildCount)
    then2("value on the closed select", lambda: pat(s(), "Value").SetValue("Python"), 9)
    then2("expand without focus", lambda: (pat(s(), "ExpandCollapse").Expand(), watch(s())), 9); print("    windows", [text(h) for h in popups()]); [tree(uia.ElementFromHandle(T.HWND(h)), 2, [200]) for h in popups()]
    then2("collapse", lambda: (pat(s(), "ExpandCollapse").Collapse(), watch(s(), .5)), 9)
    then2("focus, expand", lambda: (focus(s()), pat(s(), "ExpandCollapse").Expand(), watch(s())), 9); print("raw:", listed(options(s(), True)))
    then2("default action of Python", lambda: [pat(o, "LegacyIAccessible").DoDefaultAction() for o in options(s()) if o.CurrentName == "Python"], 9); watch(s(), .5)
    then2("again, Java by Select", lambda: (focus(s()), pat(s(), "ExpandCollapse").Expand(), time.sleep(.3), [pat(o, "SelectionItem").Select() for o in options(s()) if o.CurrentName == "Java"]), 9); watch(s(), .5)
    then2("expand and at once Python", lambda: (focus(s()), pat(s(), "ExpandCollapse").Expand(), [pat(o, "LegacyIAccessible").DoDefaultAction() for o in options(s()) if o.CurrentName == "Python"]), 9); watch(s(), .5)
    then2("closed, up", lambda: (focus(s()), state_of(s()), key(top, 0x26)), 9); then2("closed, down", lambda: (focus(s()), key(top, 0x28)), 9)
    then2("open, up, enter", lambda: (focus(s()), pat(s(), "ExpandCollapse").Expand(), time.sleep(.3), key(top, 0x26), time.sleep(.2), key(top, 13)), 9); watch(s(), .3)
    area = lambda: get("Fjord", "Edit")
    then2("line end among letters", lambda: (focus(area()), chars(top, "ab"), key(top, 13), chars(top, "cd")), 5)
    def wait_null(n): [u.SendMessageTimeoutW(T.HWND(top), 0, 0, 0, 2, 500, None) for _ in range(n)]
    then2("with waits", lambda: (focus(area()), chars(top, "\r"), chars(top, "ef"), key(top, 13), wait_null(4), chars(top, "gh"), key(top, 13), time.sleep(.05), chars(top, "ij")), 5)
    f = get("Lilac", "List"); print("list out of view", listed(options(f)))
if kind == "wpf":
    s = lambda: get("Jade", "ComboBox"); sel = pat(s(), "Selection").GetCurrentSelection(); print("chosen:", [sel.GetElement(i).CurrentName for i in range(sel.Length)])
    then2("expand", lambda: (pat(s(), "ExpandCollapse").Expand(), watch(s())), 9); print("    windows", [text(h) for h in popups()])
    then2("Python", lambda: [pat(o, "SelectionItem").Select() for o in options(s()) if o.CurrentName == "Python"], 9); then2("collapse", lambda: (pat(s(), "ExpandCollapse").Collapse(), watch(s(), .4)), 9)
    then2("closed, up", lambda: (focus(s()), key(top, 0x26)), 9)
    m = lambda: get("Stone", "MenuItem"); then2("menu", lambda: (pat(m(), "ExpandCollapse").Expand(), watch(m()))); print("    windows", [text(h) for h in popups()]); [tree(uia.ElementFromHandle(T.HWND(h)), 2, [250]) for h in popups()]
    then2("item", lambda: [pat(o, "Invoke").Invoke() for o in options(m()) if o.CurrentName == "100"], 15)
    then2("line ends", lambda: (focus(get("Fjord", "Edit")), chars(top, "ab"), key(top, 13), chars(top, "cd")), 5)
    then2("space on Small", lambda: (focus(get("Large", "RadioButton")), key(top, 32)), 10)
    then2("focus on the list", lambda: focus(get("Lilac", "List")), 11)
if kind == "winforms":
    m = lambda: get("Stone", "MenuItem"); print("closed:", listed(options(m())))
    then2("menu", lambda: (pat(m(), "Invoke").Invoke(), watch(m()))); print("    windows", [text(h) for h in popups()]); [tree(uia.ElementFromHandle(T.HWND(h)), 2, [250]) for h in popups()]; tree(m(), 2, [250])
    then2("item", lambda: [pat(o, "Invoke").Invoke() for o in options(m()) if o.CurrentName == "100"], 15); print("    windows", [text(h) for h in popups()])
    then2("item of the closed menu", lambda: [pat(o, "Invoke").Invoke() for o in options(m()) if o.CurrentName == "10"], 15)
    h = lambda n, *t: get(n, *t).CurrentNativeWindowHandle; tr = h("Branches", "Tree")
    then2("branch by UI Automation", lambda: pat(get("North", "TreeItem"), "ExpandCollapse").Expand(), 13); then2("and closed", lambda: pat(get("North", "TreeItem"), "ExpandCollapse").Collapse(), 13)
    then2("branch by plus", lambda: (pat(get("North", "TreeItem"), "SelectionItem").Select(), key(tr, 0x6b)), 13); then2("by minus", lambda: key(tr, 0x6d), 13)
    then2("plus sent", lambda: u.SendMessageW(tr, 0x100, 0x6b, 1), 13)
    a = [b for b in (h("Hazel", "Edit"),)]; print("order of the boxes from", a, [u.GetNextDlgTabItem(T.HWND(top), T.HWND(x), 0) for x in a], "parent", u.GetParent(T.HWND(a[0])))
    dt = next(c for c in [get("5/4/2026")]); then2("date, up sent", lambda: (give(dt.CurrentNativeWindowHandle), u.SendMessageW(dt.CurrentNativeWindowHandle, 0x100, 0x26, 1)), 6)
print("in the user's window:", json.load(open(os.environ["CU_USER_LOG"]))["name"]); sys.stdout.flush()
subprocess.run(["taskkill", "/F", "/IM", "msedge.exe"], capture_output=True); os._exit(0)
