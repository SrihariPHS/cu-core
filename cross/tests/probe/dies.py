"""Does an app survive that an agent's pointer and keyboard are taken away?   dies.py gtk3|gtk4|firefox|chromium SECONDS [stay|leave]
leave: a new agent for every act, as a shell command is. stay: one agent (which lets go of its devices if CU_DROP says so)."""
import json, os, signal, subprocess, sys, tempfile, time
sys.path.insert(0, "/repo/cross/tests"); from client import Agent
kind, seconds, how = sys.argv[1], float(sys.argv[2]), sys.argv[3]; pause = float(sys.argv[4]) if len(sys.argv) > 4 else 0; here = "/repo/cross/tests"; d = tempfile.mkdtemp(); err = open(d + "/err", "w")
def begin(cmd, **e): return subprocess.Popen(cmd, env={**os.environ, **e}, stdout=err, stderr=err)
page = "data:text/html,<title>Alpha</title><input aria-label='Search items'>"
cmd = {"gtk3": ["/usr/bin/python3", here + "/gtk3_app.py", "Alpha"], "gtk4": ["/usr/bin/python3", here + "/gtk4_app.py", "Alpha"], "firefox": ["firefox-esr", "--no-remote", "--profile", "/tmp/ff", page], "chromium": ["chromium", "--no-sandbox", "--force-renderer-accessibility", "--user-data-dir=" + d + "/c", "--no-first-run", page]}[kind]; os.makedirs("/tmp/ff", exist_ok=True)
user = begin(["/usr/bin/python3", here + "/user_app.py"], CU_USER_LOG=d + "/u"); time.sleep(1); Agent().tool("apps") if kind == "chromium" else None
def app(): p = begin(cmd, CU_FIXTURE_LOG=d + "/a"); time.sleep(5 if kind in ("firefox", "chromium") else 1.5); return p
p = app(); a = Agent(); end = time.time() + seconds; acts = deaths = errors = users = 0; first = ""
while time.time() < end:
    if how == "leave" and acts: time.sleep(pause); a.close(); time.sleep(0.3); a = Agent()
    if how == "busy" and acts: time.sleep(pause); p.send_signal(signal.SIGSTOP); a.close(); time.sleep(0.3); p.send_signal(signal.SIGCONT); time.sleep(0.3); a = Agent()
    o = a.act(str(p.pid), {"click": "Search items"}, {"key": "ctrl+a"}, {"type": f"x {acts}"}); acts += 1; errors += o[1]; first = first or (o[0][:200] if o[1] else "")
    if p.poll() is not None: deaths += 1; print("RESULT ended with", p.returncode, "after act", acts); p = app()
    if user.poll() is not None: users += 1; print("RESULT the user's app ended with", user.returncode); user = begin(["/usr/bin/python3", here + "/user_app.py"], CU_USER_LOG=d + "/u"); time.sleep(1)
time.sleep(1.5); print("RESULT devices left:", subprocess.run(["xinput", "list"], capture_output=True, text=True).stdout.count("cu "), "in", len(subprocess.run(["xinput", "list"], capture_output=True, text=True).stdout), "bytes")
print(f"RESULT {kind} {how} drop={os.environ.get('CU_DROP', '-')}: {acts} acts, the app ended {deaths}x, the user's app {users}x, {errors} errors {first!r}"); err.flush()
[print("RESULT   ", l.strip()[:200]) for l in open(d + "/err") if any(w in l for w in ("X Window System", "BadDevice", "XI_", "error was", "Details", "CRITICAL", "rror:"))][:8] if True else 0
sys.stdout.flush(); p.kill(); user.kill(); os._exit(0)
