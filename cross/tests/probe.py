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
print(gui())
if kind == "wpf":
    then("toggle pattern on check box", lambda: pat(get("Amber", "CheckBox"), "Toggle").Toggle(), 0)
    then("posted click on check box", lambda: click(get("Amber", "CheckBox")), 0)
    then("posted click again", lambda: click(get("Amber", "CheckBox")), 0)
    then("focus given to the window", lambda: (give(top), gui()))
    then("posted click on check box with focus", lambda: click(get("Amber", "CheckBox")), 0)
    then("SetFocus on Cedar", lambda: (get("Cedar", "Edit").SetFocus(), gui(), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus)))
    then("chars to Cedar", lambda: chars(top, "xy"), 2)
    then("SetFocus on Delta, value", lambda: (get("Delta", "Edit").SetFocus(), pat(get("Delta", "Edit"), "Value").SetValue("abc")), 3)
    then("tab", lambda: key(top, 9), 3)
    then("SetFocus on Ember, chars", lambda: (get("Ember", "Document", "Edit").SetFocus(), chars(top, "rich")), 4)
    then("return, chars", lambda: (key(top, 13), chars(top, "more")), 4)
    then("SetFocus on Birch, space", lambda: (get("Birch", "Button").SetFocus(), key(top, 32)), 1)
    then("posted click on Cedar", lambda: (click(get("Cedar", "Edit")), time.sleep(.2), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus)))
    then("click on select", lambda: click(get("Jade", "ComboBox")), 9); then("escape", lambda: key(top, 27))
    then("date value", lambda: pat(get("Grove", "Custom", "Edit", "Pane"), "Value").SetValue("2030-02-03"), 6)
    then("person types", lambda: None)
if kind == "winforms":
    h = lambda n, *t: get(n, *t).CurrentNativeWindowHandle
    then("give focus to Delta", lambda: (give(h("Delta", "Edit")), gui())); then("WM_SETTEXT-like", lambda: chars(h("Delta", "Edit"), "abc"), 3); then("focus elsewhere", lambda: give(h("Cedar", "Edit")), 3)
    then("list pattern", lambda: pat(get("Blue", "ListItem"), "SelectionItem").Select(), 11); then("list posted click", lambda: click(get("Red", "ListItem")), 11)
    then("tab pattern", lambda: pat(get("No", "TabItem"), "SelectionItem").Select(), 12); then("tab posted click", lambda: click(get("No", "TabItem")), 12)
    then("tree expand", lambda: pat(get("North", "TreeItem"), "ExpandCollapse").Expand(), 13)
    then("menu expand", lambda: pat(get("Stone", "MenuItem"), "ExpandCollapse").Expand()); then("menu item", lambda: pat(get("100", "MenuItem"), "Invoke").Invoke(), 15)
if kind == "edge":
    page = next((h for h in [None] if h), None); kids = []; u.EnumChildWindows(T.HWND(top), ctypes.WINFUNCTYPE(T.BOOL, T.HWND, T.LPARAM)(lambda h, l: kids.append(h) or True), 0)
    for h in kids: b = ctypes.create_unicode_buffer(99); u.GetClassNameW(T.HWND(h), b, 99); print("child", h, b.value, u.GetWindowThreadProcessId(h, None) == there)
    then("value on Delta", lambda: pat(get("Delta", "Edit"), "Value").SetValue("abc"), 3); then("SetFocus on Delta", lambda: (get("Delta", "Edit").SetFocus(), bool(get("Delta", "Edit").CurrentHasKeyboardFocus), gui()), 3)
    then("chars to top", lambda: chars(top, "de"), 3); then("Select(1) on Cedar", lambda: (pat(get("Cedar", "Edit"), "LegacyIAccessible").Select(1), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus)), 3)
    then("value on Ember", lambda: pat(get("Ember", "Edit"), "Value").SetValue("rich"), 4)
    doc = get("Fuzz", "Document"); then("SetFocus on the document", lambda: (doc.SetFocus(), bool(get("Cedar", "Edit").CurrentHasKeyboardFocus)))
    month = next((e for e in [get("Month Grove"), get("Month")] if e), None); then("month", lambda: (month.SetFocus(), chars(top, "11")), 6)
    if month: then("month value", lambda: pat(month, "RangeValue").SetValue(7) if pat(month, "RangeValue") else say(month), 6)
    then("date value", lambda: pat(get("Grove"), "Value").SetValue("2030-02-03"), 6)
    then("number", lambda: pat(get("Hazel", "Spinner"), "RangeValue").SetValue(5), 7); then("range", lambda: pat(get("Iris", "Slider"), "RangeValue").SetValue(5), 8)
print("in the user's window:", json.load(open(os.environ["CU_USER_LOG"]))["name"]); sys.stdout.flush()
subprocess.run(["taskkill", "/F", "/IM", "msedge.exe"], capture_output=True); os._exit(0)
