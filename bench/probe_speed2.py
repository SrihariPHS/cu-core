import os
import sys; sys.path.insert(0, "bench")
import importlib.util, time, subprocess
spec = importlib.util.spec_from_file_location("benchmod", os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/bench/bench.py"))
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)
subprocess.run(["pkill","-x","Calculator"]); subprocess.run(["pkill","-x","Clock"]); time.sleep(0.6)
srv = B.Server("coreuse", os.path.expanduser("~/.local/bin/coreuse"))
A = B.Coreuse(srv)
def timed(label, fn):
    t0=time.monotonic(); r=fn(); print(f"{label}: {(time.monotonic()-t0)*1000:.0f}ms -> {str(r)[:90]}"); return r
timed("launch Clock", lambda: A.launch("com.apple.clock"))
timed("state Clock (1st, warmed?)", lambda: A.state("com.apple.clock")["ok"])
timed("state Clock (2nd)", lambda: A.state("com.apple.clock")["ok"])
timed("quit Clock", lambda: A.quit("com.apple.clock"))
timed("launch Calculator", lambda: A.launch("com.apple.calculator"))
A.activate("com.apple.calculator")
for i in range(3):
    timed(f"press Return #{i} (front)", lambda: A.press("Return"))
timed("press cmd+q (menu, 1st)", lambda: A.press("cmd+q"))
timed("launch Calculator again", lambda: A.launch("com.apple.calculator"))
timed("press cmd+q (menu, cached)", lambda: A.press("cmd+q"))
srv.stop()
