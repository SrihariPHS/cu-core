#!/usr/bin/env python3
"""tests/fuzz.py on Windows, behind the user's window, which must keep the front and get none of the keys.
    py tests/winfuzz.py win_app.exe edge|wpf|winforms [--covered] [arguments of fuzz.py]        (win_app.exe: see win_app.c; CU = path of cu.exe)
--covered: the user's window hides the app completely."""
import os, shutil, subprocess, sys, tempfile, time
from client import Agent
here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); os.environ["CU_USER_LOG"] = os.path.join(d, "user.json"); started = []
exe, kind, rest = sys.argv[1], sys.argv[2], sys.argv[3:]; covered = "--covered" in rest; rest = [r for r in rest if r != "--covered"]
port = rest[rest.index("--port") + 1] if "--port" in rest else "8941"
def begin(*command, **k): started.append(subprocess.Popen(command, **k)); return started[-1]
mine = os.path.join(d, "person.exe"); shutil.copy(exe, mine); kind == "build" or (begin(mine, "user"), time.sleep(2))
if covered: a = Agent(); print(a.act("person", {"move": [0, 0]}, {"size": [1600, 1200]})[0]); a.close()
if kind == "edge":
    edge = next(p for p in (os.path.expandvars(v + r"\Microsoft\Edge\Application\msedge.exe") for v in ("%ProgramFiles(x86)%", "%ProgramFiles%")) if os.path.exists(p))
    command = f'"{edge}" "--user-data-dir={d}\\edge" --no-first-run --no-default-browser-check --new-window {{url}}'
else:
    net = os.path.expandvars(r"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319"); app = os.path.join(d, "fuzz_app.exe"); need = [r"WPF\PresentationFramework", r"WPF\PresentationCore", r"WPF\WindowsBase", "System.Xaml", "System.Windows.Forms", "System.Drawing", "System.Data", "System.Data.DataSetExtensions", "System.Xml", "System.Web.Extensions", "System.Core"]
    subprocess.run([net + r"\csc.exe", "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001", "/out:" + app, *(f"/r:{net}\\{n}.dll" for n in need), os.path.join(here, "win_fuzz_app.cs")], check=True)
    command = f'"{app}" {kind} {port}'
    if kind == "build": shutil.copy(app, rest[0]); sys.exit()
r = subprocess.run([sys.executable, os.path.join(here, "..", "..", "tests", "fuzz.py"), "--user", "person", "--open", command.replace("\\", "/"), "--port", port, *(["--branches"] if kind == "winforms" else []), *rest])
[subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True) for p in started]
crash = os.environ["CU_USER_LOG"] + ".crash"
if os.path.exists(crash): print("the app ended with", open(crash, encoding="utf-8").read())
# Extra runs only on the measurement branch. Keep the result of every run.
result = r.returncode
if kind == "winforms":
    for fixture in ("wpf", "web"):
        print("Regression suite", fixture, flush=True)
        result |= subprocess.run([sys.executable, os.path.join(here, "winapps.py"), exe, fixture]).returncode
    for engine, seed, port in [("wpf", 170611, 8951), ("edge", 172611, 8952)]:
        for i in range(2):
            print("Replay", engine, seed, i, flush=True)
            trial = [sys.executable, __file__, exe, engine, "--front", "--seed", str(seed), "--pages", "1", "--port", str(port + 10 * i), "-v"]
            result |= subprocess.run(trial).returncode
        start = 2000000 + int(rest[rest.index("--seed") + 1])
        thing = "area" if engine == "wpf" else "count"
        print("Fresh", engine, start, flush=True)
        result |= subprocess.run([sys.executable, __file__, exe, engine, "--front", "--seed", str(start), "--mood", "slow", "--kind", thing, "--pages", "100", "--seconds", "55", "--port", str(port+20), "-v"]).returncode
sys.exit(result)
