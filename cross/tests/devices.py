#!/usr/bin/env python3
"""An agent's own pointer and keyboard come and go without harm: while they are there Chromium does not hear the user's keys, and GTK ends
if they go before it has read that they were over it.   cu --space -- python3 tests/devices.py"""
import ctypes, json, os, signal, subprocess, sys, tempfile, threading, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); USER = d + "/user.json"
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout.strip()
ours = lambda: sh("xinput", "list").count("cu ")
def until(ok, s=5):
    end = time.time() + s
    while time.time() < end and not ok(): time.sleep(0.05)
    return ok()
def app(kind, name): return subprocess.Popen([sys.executable, f"{here}/{kind}_app.py", name], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/{name}"}, stderr=subprocess.DEVNULL)
apps = {"gtk3": app("gtk3", "Alpha"), "gtk4": app("gtk4", "Bravo")}; user = subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": USER}, stderr=subprocess.DEVNULL)
# Side by side: what lies under another window never has our pointer over it for long.
def place(name, x): sh("wmctrl", "-r", name, "-e", f"0,{x},40,-1,-1")
time.sleep(2.5); place("TheUser", 1100); place("Alpha", 0); place("Bravo", 0); sh("wmctrl", "-a", "TheUser"); time.sleep(0.3); typing, typed = True, 0
x = ctypes.CDLL("libX11.so.6"); x.XOpenDisplay.restype = ctypes.c_void_p
display = ctypes.c_void_p(x.XOpenDisplay(None)); x.XAutoRepeatOff(display); x.XSync(display, 0)  # on a slow computer a key is held for so long that it repeats by itself
def type_away():
    global typed
    while typing: sh("xdotool", "key", "u"); typed += 1; time.sleep(0.05)
t = threading.Thread(target=type_away, daemon=True); t.start()
steps = lambda i: ({"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"x {i}"})

a = Agent(); o = a.act("Alpha", *steps(0)); check(not o[1] and until(lambda: ours() == 0, 2), "an agent that rests has no pointer and keyboard", (o[0], sh("xinput", "list")))
o = a.act("Alpha", *steps(1)); check(not o[1], "the next act makes new ones", o[0]); a.close()

# A popup of another app must not keep our pointer. Even one with the same name and kind as our old resting windows.
class Attributes(ctypes.Structure):
    _fields_ = [("pixels", ctypes.c_ulong * 4), ("gravity_and_backing", ctypes.c_int * 3), ("backing", ctypes.c_ulong * 2),
                ("save_under", ctypes.c_int), ("masks", ctypes.c_long * 2), ("override_redirect", ctypes.c_int),
                ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]
attributes = Attributes(override_redirect=1)
popup = x.XCreateWindow(display, x.XDefaultRootWindow(display), 5, 5, 1, 1, 0, 0, 2, None, 1 << 9, ctypes.byref(attributes))  # InputOnly
a = Agent(); name = f"cu {a.p.pid}"
x.XStoreName(display, popup, name.encode()); x.XMapWindow(display, popup); x.XSync(display, 0)
def owner(pid): sh("xprop", "-id", str(popup), "-f", "_NET_WM_PID", "32c", "-set", "_NET_WM_PID", str(pid))
owner(os.getpid())
o = a.act("Alpha", *steps(2))
check(not o[1] and until(lambda: ours() == 0, 2), "another app's popup does not keep our pointer", o[0])
owner(apps["gtk3"].pid)
o = a.act("Alpha", *steps(3)); time.sleep(1)
check(not o[1] and ours() > 0, "our app's popup keeps the pointer", o[0])
x.XUnmapWindow(display, popup); x.XSync(display, 0)
check(until(lambda: ours() == 0, 2), "closing it frees the pointer without another act")
a.close(); time.sleep(0.3)
check(name in sh("xprop", "-id", str(popup), "WM_NAME"), "a matching window name does not make a window ours")
x.XCloseDisplay(display)

def ends(kind, times, stop):
    """Every act by a new agent, as a shell command is. `stop`: the app hangs when the agent goes, and hears of all of it later."""
    global apps
    dead = wrong = 0; p = apps[kind]
    for i in range(times):
        b = Agent(); wrong += b.act(str(p.pid), *steps(i))[1]
        if stop: p.send_signal(signal.SIGSTOP)
        b.close(); time.sleep(0.25)
        if stop: p.send_signal(signal.SIGCONT); time.sleep(0.2)
        if p.poll() is not None: dead += 1; p = apps[kind] = app(kind, f"Again{i}"); time.sleep(1.5)
    return dead, wrong
for kind in apps:
    for stop in (False, True): r = ends(kind, 8, stop); check(r == (0, 0), f"{kind}: 8 agents came and went{' while it hung' if stop else ''}, and it is still there", f"it ended {r[0]}x, {r[1]} acts failed")

p = apps["gtk4"]; a = Agent(); a.act(str(p.pid), *steps(9)); p.send_signal(signal.SIGSTOP); a.close(); time.sleep(1.5); had = ours(); front = sh("xdotool", "getactivewindow", "getwindowname"); p.send_signal(signal.SIGCONT)
check(had > 0 and until(lambda: ours() == 0) and p.poll() is None, "they stay as long as an app hangs, and go when it answers, also if the agent has left", (had, ours(), p.poll()))
check("TheUser" in front, "the user's window has the keyboard meanwhile", front)
a = Agent(); a.act(str(p.pid), *steps(10)); a.p.kill(); a.p.wait(); check(until(lambda: ours() == 0) and p.poll() is None, "an agent that is killed leaves none", (ours(), p.poll()))

# A window manager tells an app to take the focus while the agent works in it, and the app hangs just then. It reads that when the agent has
# left, and the keyboard it takes must not be the user's.
class Message(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("sent", ctypes.c_int), ("display", ctypes.c_void_p), ("window", ctypes.c_ulong),
                ("message", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("rest", ctypes.c_long * 12)]
x.XInternAtom.restype = ctypes.c_ulong; display = ctypes.c_void_p(x.XOpenDisplay(None)); atom = lambda s: x.XInternAtom(display, s, 0)
def take_focus(w):
    m = Message(type=33, display=display, window=w, message=atom(b"WM_PROTOCOLS"), format=32); m.data[0] = atom(b"WM_TAKE_FOCUS")
    x.XSendEvent(display, ctypes.c_ulong(w), 0, ctypes.c_long(0), ctypes.byref(m)); x.XSync(display, 0)
for kind, p in apps.items():
    taken = 0; w = next(int(l.split()[0], 16) for l in sh("wmctrl", "-lp").splitlines() if l.split()[2] == str(p.pid))
    for i in range(4):
        a = Agent(); a.act(str(p.pid), *steps(i)); p.send_signal(signal.SIGSTOP); take_focus(w); a.close(); time.sleep(0.4)
        p.send_signal(signal.SIGCONT); time.sleep(0.5); taken += "TheUser" not in sh("xdotool", "getwindowfocus", "getwindowname")
    check(taken == 0, f"{kind}: told to take the focus while it hangs, it does not take the user's", f"{taken} of 4 times")
x.XCloseDisplay(display)
typing = False; t.join(); time.sleep(0.3); text = json.load(open(USER))["text"]
check(text == "u" * typed, f"the user's {typed} keys all arrived", (typed, len(text), text.replace("u", "")))

# GTK 4 asks for the pointers there are as it starts, and only then to hear of new ones. An app that starts while an agent's come and go must not end up
# with half of the story: it would complain about it, or end.
broken = []; n = 0; going = True
def work():
    while going: b = Agent(); b.act("Alpha", *steps(n)); time.sleep(0.05); b.close()
t = threading.Thread(target=work, daemon=True); t.start()
for i in range(12):
    logs = [f"{d}/start{i}{k}" for k in "ab"]
    two = [subprocess.Popen([sys.executable, f"{here}/gtk4_app.py", f"Start{i}{k}"], env={**os.environ, "CU_FIXTURE_LOG": f"{d}/s{k}"}, stdout=open(l, "w"), stderr=subprocess.STDOUT) for k, l in zip("ab", logs)]
    until(lambda: all(sh("xdotool", "search", "--name", f"^Start{i}{k}$") for k in "ab"), 8); time.sleep(0.8)
    broken += [(i, x.poll(), open(l).read()[:300]) for x, l in zip(two, logs) if x.poll() is not None or "CRITICAL" in open(l).read()]; n += 2; [(x.kill(), x.wait()) for x in two]
going = False; t.join()
check(not broken, f"{n} apps started while agents came and went, and none was broken by it", broken)

# On this private display an unrelated master has the name of a dead agent. Neither the agent nor its helper owns it.
other = "cu 2147483647 1"
subprocess.run(["xinput", "create-master", other], check=True)
identifier = sh("xinput", "list", "--id-only", other + " pointer")
a = Agent(); o = a.act("Alpha", *steps(11)); a.close()
def masters(): return [line for line in sh("xinput", "list").splitlines() if "master pointer" in line and "cu " in line]
until(lambda: len(masters()) <= 1)
check(not o[1] and identifier.isdigit() and sh("xinput", "list", "--id-only", other + " pointer") == identifier,
      "a matching name does not make another pointer ours", (o[0], identifier, masters()))
[x.kill() for x in [*apps.values(), user]]; done()
