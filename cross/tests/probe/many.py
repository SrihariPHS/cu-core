"""4 agents, 4 GTK 3 apps, acts as fast as they come.  many.py SECONDS"""
import os, random, subprocess, sys, tempfile, threading, time
sys.path.insert(0, "/repo/cross/tests"); from client import Agent
end = time.time() + float(sys.argv[1]) + 3; d = tempfile.mkdtemp(); n = [0]; ends = [0]
def start(name): return subprocess.Popen(["/usr/bin/python3", "/repo/cross/tests/gtk3_app.py", name], env={**os.environ, "GDK_SYNCHRONIZE": "1", "CU_FIXTURE_LOG": f"{d}/{name}"}, stderr=open(f"{d}/{name}.err", "w"))
def work(i):
    name = f"App{i}"; p = start(name); time.sleep(3); a = Agent(); r = random.Random(i)
    while time.time() < end:
        a.act(str(p.pid), {"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"x {n[0]}"}); n[0] += 1; time.sleep(r.uniform(0.3, 0.9))
        if p.poll() is not None: ends[0] += 1; print("RESULT ended", p.returncode, open(f"{d}/{name}.err").read()[-5200:].replace("\n", "\nRESULT  "), flush=True); name += "b"; p = start(name); time.sleep(2)
    a.close(); p.kill()
ts = [threading.Thread(target=work, args=(i,)) for i in range(4)]; [t.start() for t in ts]; [t.join() for t in ts]; print(f"RESULT {n[0]} acts, {ends[0]} ended"); sys.stdout.flush(); os._exit(0)
