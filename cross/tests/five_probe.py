"""Which calls get slow when five agents make them together, and what everybody waits for then."""
import glob, json, os, shutil, subprocess, sys, tempfile, threading, time
from client import Agent
d = tempfile.mkdtemp(); names = ["alpha", "bravo", "cedar", "delta", "ember"]; apps = []
def app(name, *args):
    exe = os.path.join(d, name + ".exe"); shutil.copy(sys.argv[1], exe); p = os.path.join(d, name + ".json")
    apps.append(subprocess.Popen([exe, *args], env={**os.environ, "CU_APP_LOG": p, "CU_USER_LOG": p}))
for n in names: app(n)
time.sleep(3); app("person", "user"); time.sleep(2); agents = [Agent() for _ in names]
def together(what, call, k=5):
    out = [None] * k
    def run(i): t = time.perf_counter(); r = call(agents[i], names[i]); out[i] = (round(time.perf_counter() - t, 2), "ERR " + r[0][:90].replace("\n", " | ") if r[1] else f"{r[0].count(chr(10))} lines")
    ts = [threading.Thread(target=run, args=(i,)) for i in range(k)]; [t.start() for t in ts]; [t.join() for t in ts]; print(f"{what} x{k}:", out, flush=True)
print("cores", os.cpu_count(), "readers", os.environ.get("CU_READERS"))
S = lambda a, n: a.tool("state", app=n)
for k in (1, 2, 3, 5, 5): together("state", S, k)
for what, steps in (("set name", [{"set": "Name", "value": "x"}]), ("set qty", [{"set": "Quantity", "value": 3}]), ("drop-down", [{"set": "Country", "value": "Brazil"}]), ("type", [{"click": "Notes"}, {"type": "abc"}]), ("ctrl+a", [{"click": "Notes"}, {"key": "ctrl+a"}]), ("key then set", [{"click": "Notes"}, {"key": "ctrl+a"}, {"set": "Name", "value": "y"}]), ("menu", [{"menu": "Format > Bold"}])):
    for k in (1, 5): together(what, lambda a, n: a.act(n, *steps), k)
    together("  state after it", S)
[p.kill() for p in apps]; sys.stdout.flush(); os._exit(0)
