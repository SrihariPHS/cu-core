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
root = uia.ElementFromHandle(top); time.sleep(2 if kind == "edge" else 0); root = uia.ElementFromHandle(top); tree(root)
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
if kind == "wpf":
    has = lambda n, *t: bool(get(n, *t).CurrentHasKeyboardFocus); win = uia.ElementFromHandle(top); legacy = lambda n, *t: pat(get(n, *t), "LegacyIAccessible")
    then2("A Select(1) on Delta", lambda: (legacy("Delta", "Edit").Select(1), has("Delta", "Edit"), gui())); then2("A chars", lambda: chars(top, "abc"), 3)
    then2("B focus to the window", lambda: (give(top), gui(), uia.GetFocusedElement().CurrentName)); then2("B then SetFocus on Delta", lambda: (get("Delta", "Edit").SetFocus(), has("Delta", "Edit"))); then2("B chars", lambda: chars(top, "def"), 3)
    then2("C focus to the window", lambda: (give(top), gui())); then2("C then Select(1) on Cedar", lambda: (legacy("Cedar", "Edit").Select(1), has("Cedar", "Edit"), gui())); then2("C chars", lambda: chars(top, "ghi"), 2)
    then2("D window Select(1)", lambda: (pat(win, "LegacyIAccessible").Select(1), has("Cedar", "Edit"), gui())); then2("D Ember", lambda: (legacy("Ember", "Document").Select(1), has("Ember", "Document"))); then2("D chars", lambda: chars(top, "rich"), 4)
    then2("D Birch space", lambda: (legacy("Birch", "Button").Select(1), key(top, 32)), 1)
    def attached(f):
        fg = u.GetWindowThreadProcessId(T.HWND(me), None); return f()
    then2("E SendMessage WM_SETFOCUS", lambda: (u.SendMessageW(top, 7, 0, 0), gui(), has("Birch", "Button"))); then2("E chars", lambda: (legacy("Fjord", "Edit").Select(1), has("Fjord", "Edit"), chars(top, "xyz")), 5)
    items = pat(get("Jade", "ComboBox"), "ItemContainer"); names_, last_ = [], None
    for _ in range(5):
        try: last_ = items.FindItemByProperty(last_, 0, None)
        except Exception as x: names_.append(repr(x)[:80]); break
        if not last_: break
        names_.append(last_.CurrentName)
    print("items", names_); then2("choose closed", lambda: pat(items.FindItemByProperty(None, U.UIA_NamePropertyId, "Python"), "SelectionItem").Select(), 9)
if kind == "winforms":
    h = lambda n, *t: get(n, *t).CurrentNativeWindowHandle
    then2("give focus to Delta", lambda: (give(h("Delta", "Edit")), gui())); then2("next tab", lambda: (u.GetNextDlgTabItem(T.HWND(top), T.HWND(h("Delta", "Edit")), 0), h("Ember", "Document")))
    then2("cell", lambda: pat(get("January Row 0"), "Value").SetValue("77"), 14)
if kind == "edge":
    doc = get("Fuzz", "Document"); tree(doc, 0, [-200])
    for n in "Cedar", "Ember", "Fjord": e = get(n, "Edit"); print(n, "|", *[repr(e.GetCurrentPropertyValue(getattr(U, "UIA_" + q + "PropertyId"))) for q in "AriaRole AriaProperties LocalizedControlType ItemType ItemStatus FullDescription IsRequiredForForm LegacyIAccessibleRole LegacyIAccessibleState LegacyIAccessibleDescription IsTextChildPatternAvailable IsTextEditPatternAvailable IsScrollItemPatternAvailable".split()])
    then2("value on Ember", lambda: pat(get("Ember", "Edit"), "Value").SetValue("rich"), 4); then2("Ember has", lambda: tree(get("Ember", "Edit"), 1, [0]))
    then2("Select(1) on Cedar", lambda: (pat(get("Cedar", "Edit"), "LegacyIAccessible").Select(1), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus), gui())); then2("Cedar chars", lambda: chars(top, "XY"), 2); then2("Select(1) on the document", lambda: (pat(doc, "LegacyIAccessible").Select(1), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus)), 2)
    then2("SetFocus on Ember, chars", lambda: (get("Ember", "Edit").SetFocus(), gui(), chars(top, "XY")), 4); then2("SetFocus on the document", lambda: (doc.SetFocus(), bool(get("Ember", "Edit").CurrentHasKeyboardFocus)), 4)
    then2("cell", lambda: (pat(get("Pearl"), "Value"), say(get("Pearl"))))
print("in the user's window:", json.load(open(os.environ["CU_USER_LOG"]))["name"]); sys.stdout.flush()
subprocess.run(["taskkill", "/F", "/IM", "msedge.exe"], capture_output=True); os._exit(0)
