#!/usr/bin/env python3
"""Probe only: what reading and acting cost on real Windows windows. python tests/probe.py win_app.exe GROUP...   (CU = path of cu.exe)"""
import ctypes, os, re, shutil, statistics as st, subprocess, sys, tempfile, threading, time
from client import Agent, CU
here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); os.environ["CU_USER_LOG"] = os.path.join(d, "user.json"); started = []
def begin(*c, **k): started.append(subprocess.Popen(c, **k)); return started[-1]
def row(what, ms, more=""): ms = sorted(ms); print(f"ROW {what:44} n={len(ms):3} min {ms[0]:7.1f} median {st.median(ms):7.1f} max {ms[-1]:7.1f}  {more}", flush=True)
def until(ok, s=25):
    end = time.time() + s
    while time.time() < end:
        if ok(): return True
        time.sleep(0.2)
    print("TIMED OUT", flush=True); return False
who = os.path.join(d, "person.exe"); shutil.copy(sys.argv[1], who); begin(who, "user"); time.sleep(2)
net = os.path.expandvars(r"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319"); probe = os.path.join(d, "probe.exe"); need = [r"WPF\PresentationFramework", r"WPF\PresentationCore", r"WPF\WindowsBase", "System.Xaml", "System.Windows.Forms", "System.Drawing", "System.Data", "System.Xml", "System.Core"]
subprocess.run([net + r"\csc.exe", "/nologo", "/target:winexe", "/platform:x64", "/out:" + probe, *(f"/r:{net}\\{n}.dll" for n in need), os.path.join(here, "probe_app.cs")], check=True)
a = Agent(); state = lambda app, **k: a.tool("state", app=app, **k)
class T(ctypes.Structure): _fields_ = [("a", ctypes.c_ulonglong)]
def cpu(p):
    k = ctypes.windll.kernel32; t = [ctypes.c_ulonglong() for _ in range(4)]; k.GetProcessTimes(ctypes.c_void_p(int(p._handle)), *[ctypes.byref(x) for x in t]); return (t[2].value + t[3].value) / 1e4
def memory(p): o = subprocess.run(["tasklist", "/FI", f"PID eq {p.pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout; return o.strip().split('","')[-1].strip('"')
def big(kind, rows, times=8):
    app = "Probe " + kind; begin(probe, kind, str(rows))
    if not until(lambda: "Count" in state(app)[0]): print(state(app)[0][:600]); return
    o = [state(app) for _ in range(times)]; row(f"{kind} {rows}: state", [x[2] for x in o], f"{len(o[-1][0].splitlines())} lines{' PARTIAL' if 'partial' in o[-1][0] else ''}")
    o = [a.act(app, {"click": "Count"}) for _ in range(times)]; row(f"{kind} {rows}: click", [x[2] for x in o], f"{sum(x[1] for x in o)} errors; {o[-1][0].splitlines()[1:2]}")
    o = [a.act(app, {"set": "Title", "value": f"new {i}"}) for i in range(times)]; row(f"{kind} {rows}: set", [x[2] for x in o], f"{sum(x[1] for x in o)} errors")
    if kind in ("wpf", "wpfgrid", "forms"): o = [state(app, find=f"File {rows - 3 - i}") for i in range(3)]; row(f"{kind} {rows}: find a far row", [x[2] for x in o], o[-1][0].splitlines()[-1][:80])
    if kind in ("wpf", "forms"): o = [a.act(app, {"click": f"File {rows // 2 + i}"}) for i in range(3)]; row(f"{kind} {rows}: click a far row", [x[2] for x in o], f"{sum(x[1] for x in o)} errors {o[-1][0].splitlines()[:1]}")
    started.pop().kill(); time.sleep(0.5)
def start():
    row("cu apps, a new process", [(lambda t: (subprocess.run([CU, "apps"], capture_output=True), (time.perf_counter() - t) * 1000)[1])(time.perf_counter()) for _ in range(12)])
    first = []
    for _ in range(6): t = time.perf_counter(); b = Agent(); b.tool("state", app="person"); first.append((time.perf_counter() - t) * 1000); b.close()
    row("cu mcp, started until the first state", first); row("state of a small window", [state("person")[2] for _ in range(20)]); row("apps", [a.tool("apps")[2] for _ in range(20)])
    b = Agent(); b.tool("apps"); time.sleep(1); c = cpu(b.p); time.sleep(5); print(f"ROW idle, never acted: {(cpu(b.p) - c) / 50:.2f}% of a processor, {memory(b.p)}", flush=True)
    b.act("person", {"hover": [5, 5]}); c = cpu(b.p); time.sleep(5); print(f"ROW just after an act (armed): {(cpu(b.p) - c) / 50:.2f}% of a processor, {memory(b.p)}", flush=True); time.sleep(2); c = cpu(b.p); time.sleep(5); print(f"ROW 7 s after: {(cpu(b.p) - c) / 50:.2f}%", flush=True); b.close()
def frozen():
    begin(probe, "frozen", "8000"); begin(probe, "forms", "20"); app = "Probe frozen"
    until(lambda: "Freeze" in state(app)[0]); until(lambda: "Count" in state("Probe forms")[0])
    for i in range(2):
        t = a.act(app, {"click": "Freeze"}); print("ROW press that freezes the app", round(t[2]), t[0].splitlines()[:2], flush=True)
        for what, f in (("state of the frozen app", lambda: state(app)), ("state of another app", lambda: state("Probe forms")), ("apps", lambda: a.tool("apps")), ("act in another app", lambda: a.act("Probe forms", {"click": "Count"})), ("click in the frozen app", lambda: a.act(app, {"click": "Count"}))):
            o = f(); print(f"ROW while frozen: {what:28} {o[2]:7.0f} ms  error {o[1]}  {o[0].splitlines()[:3]}", flush=True)
        time.sleep(9); print("ROW after:", state(app)[0].splitlines()[-4:], flush=True)
def real():
    begin("notepad.exe"); o = a.tool("open", app="explorer", file=os.path.expandvars(r"%WINDIR%\System32")); row("open File Explorer on System32", [o[2]], f"{len(o[0].splitlines())} lines")
    for name in ("explorer", "notepad"): o = [state(name) for _ in range(8)]; row(name + ": state", [x[2] for x in o], f"{len(o[-1][0].splitlines())} lines{' PARTIAL' if 'partial' in o[-1][0] else ''}")
    o = [state("explorer", find="xcopy") for _ in range(3)]; row("explorer: find a far file", [x[2] for x in o], o[-1][0].splitlines()[-1][:100])
    begin("cmd.exe", "/c", "start", "ms-settings:"); time.sleep(5); print(a.tool("apps")[0], flush=True)
    for name in ("Settings", "mmc", "regedit", "conhost", "WindowsTerminal"):
        if name == "mmc": begin("mmc.exe", "services.msc"); time.sleep(5)
        if name == "regedit": begin("regedit.exe"); time.sleep(3)
        if name == "conhost": begin("conhost.exe", "cmd.exe", "/k", "dir", r"C:\Windows\System32"); time.sleep(3)
        o = [state(name) for _ in range(5)]; row(name + ": state", [x[2] for x in o], f"error {o[-1][1]}, {len(o[-1][0].splitlines())} lines{' PARTIAL' if 'partial' in o[-1][0] else ''}: {o[-1][0][:160]!r}")
def page(name, body):
    p = os.path.join(d, name + ".html"); open(p, "w", encoding="utf-8").write(f"<title>{name}</title><input aria-label=Title><button onclick=\"this.nextSibling.textContent=++n\">Count</button><b>0</b><script>n=0</script>" + body); return "file:///" + p.replace("\\", "/")
def web():
    edge = next(p for p in (os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe") for v in ("%ProgramFiles(x86)%", "%ProgramFiles%")) if os.path.exists(p)); table = lambda n: "<table>" + "".join(f"<tr><td>File {i}<td>{i * 7} KB<td>Text<td><a href=#>Open</a>" for i in range(n)) + "</table>"; text = lambda n: "".join(f"<p>Line {i} with <a href=#>a link {i}</a> and <b>bold</b> words" for i in range(n))
    for name, body in (("small", ""), ("text500", text(500)), ("text5000", text(5000)), ("table2000", table(2000))):
        begin(edge, f"--user-data-dir={d}\\edge", "--no-first-run", "--no-default-browser-check", "--new-window", page(name, body))
        if not until(lambda: "Count" in (o := state("msedge", window=name)[0]) and name in o, 40): print(state("msedge")[0][:500]); continue
        o = [state("msedge") for _ in range(6)]; row(f"edge {name}: state", [x[2] for x in o], f"{len(o[-1][0].splitlines())} lines{' PARTIAL' if 'partial' in o[-1][0] else ''}")
        o = [a.act("msedge", {"click": "Count"}) for _ in range(6)]; row(f"edge {name}: click", [x[2] for x in o], f"{sum(x[1] for x in o)} errors")
        o = [a.act("msedge", {"set": "Title", "value": f"new {i}"}) for i in range(6)]; row(f"edge {name}: set", [x[2] for x in o], f"{sum(x[1] for x in o)} errors")
def many():
    """The same acts by 1, 4 and 8 agents, each in an app of its own."""
    for n in (1, 4, 8):
        apps = [begin(probe, "forms", "30") for _ in range(n)]; agents = [Agent() for _ in apps]; took = []; bad = []
        for g, p in zip(agents, apps): until(lambda: "Count" in g.tool("state", app=str(p.pid))[0])
        def work(g, p):
            for i in range(10): o = g.act(str(p.pid), {"set": "Title", "value": f"n {i}"}, {"click": "Count"}); took.append(o[2]); bad.append(o[1] or f"count {i + 1}" not in g.tool("state", app=str(p.pid))[0])
        t = time.time(); ts = [threading.Thread(target=work, args=x) for x in zip(agents, apps)]; [x.start() for x in ts]; [x.join() for x in ts]; row(f"{n} agents, set and click", took, f"{sum(bad)} wrong, {time.time() - t:.1f} s"); [g.close() for g in agents]; [p.kill() for p in apps]
def measure(app): sys.stdout.flush(); subprocess.run([CU, "measure", app], timeout=170)
def parts():
    for kind, n in (("forms", 200), ("tree", 1000), ("forms", 2000)): print("== parts of", kind, n, flush=True); p = begin(probe, kind, str(n)); time.sleep(3); measure(str(p.pid)); started.pop().kill(); time.sleep(0.5)
def wparts():
    for kind, n in (("wpfmany", 150), ("wpfgrid", 2000)): print("== parts of", kind, n, flush=True); p = begin(probe, kind, str(n)); time.sleep(4); measure(str(p.pid)); started.pop().kill(); time.sleep(0.5)
def pparts():
    edge = next(p for p in (os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe") for v in ("%ProgramFiles(x86)%", "%ProgramFiles%")) if os.path.exists(p)); body = "".join(f"<p>Line {i} with <a href=#>a link {i}</a> and <b>bold</b> words" for i in range(500))
    begin(edge, f"--user-data-dir={d}\\edge", "--no-first-run", "--no-default-browser-check", "--new-window", page("text500", body)); until(lambda: "Count" in state("msedge")[0], 40); print("== parts of a page", flush=True); measure("text500")
def xparts(): a.tool("open", app="explorer", file=os.path.expandvars(r"%WINDIR%\System32")); print("== parts of explorer", flush=True); measure("System32")
def typing():
    """Keys sent to the front window all at once: does every letter arrive? (Notepad of Windows 11 repeats some for others.)"""
    begin("notepad.exe"); until(lambda: "notepad" in a.tool("apps")[0].lower()); text = "Send the report to the team today, x-y.z_1 Hello World 123!"; bad = 0
    for i in range(15):
        a.act("notepad", {"key": "ctrl+a"}, {"key": "delete"}, {"type": text}, foreground=True); s = state("notepad")[0]; ok = text in s; bad += not ok
        if not ok: print("ROW typed, but it reads", [l for l in s.splitlines() if "Text" in l][:2], flush=True)
    print(f"ROW typing in front: {bad} of 15 wrong", flush=True)
for g in sys.argv[2:]:
    print("== " + g, flush=True)
    try:
        if g in globals(): globals()[g]()
        else: k, n = g.split(":"); big(k, int(n))
    except Exception as e: print("PROBE FAILED", g, repr(e), flush=True)
[subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True) for p in started]; os._exit(0)
