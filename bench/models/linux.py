#!/usr/bin/env python3
"""The Linux build used by real models, scored by what ended up in files or in the page. The apps run on a private screen in
a container (`cu --space`), behind a window that stands in for the user and counts every loss of focus.

    python3 bench/models/linux.py --container cu-dev --model haiku --model luna [--tasks calc,web] [--runs 1] --out results.json
"""
import argparse, json, os, re, subprocess, tempfile, time

p = argparse.ArgumentParser(); p.add_argument("--container", required=True); p.add_argument("--model", action="append", required=True); p.add_argument("--tasks"); p.add_argument("--runs", type=int, default=1); p.add_argument("--out", required=True)
o = p.parse_args()
def box(cmd, **k): return subprocess.run(["docker", "exec", o.container, "sh", "-c", cmd], capture_output=True, text=True, **k).stdout
SPACE = "/tmp/bench/env"
JOIN = f". {SPACE}; exec /target/release/cu mcp"
page = lambda: json.loads(box("cat /tmp/bench/web.json") or "{}"); digits = lambda s: re.sub(r"[,\s]", "", s)
order = lambda d: d.get("name") == "Grace" and d.get("email") == "grace@example.com" and d.get("country") == "Brazil" and d.get("gift") and d.get("speed") == "fast" and "leave at door" in d.get("comments", "").lower() and d.get("qty") == "5" and d.get("submitted")
FORM = "An order form is open in {}. Fill it in: name Grace, email grace@example.com, country Brazil, gift wrap on, speed fast, comments: leave at door, quantity 5. Then place the order."
TASKS = {
 "calc": ("In Galculator, work out 48271 × 936 and tell me the result.", "", lambda a: "45181656" in digits(a)),
 "save": ("In Mousepad, make a new document that says exactly: Quarterly report draft. Save it as /tmp/bench/files/report.txt.", "", lambda a: box("cat /tmp/bench/files/report.txt").strip().rstrip(".") == "Quarterly report draft"),
 "edit": ("Open /tmp/bench/files/letter.txt in Mousepad, change Tuesday to Friday, add a last line that says Regards, Sam and save the file.", "",
          lambda a: (lambda t: "on Friday at" in t and "Tuesday" not in t and t.strip().endswith("Regards, Sam") and "Bring the plan." in t)(box("cat /tmp/bench/files/letter.txt"))),
 "firefox": (FORM.format("Firefox"), "firefox-esr", lambda a: order(page())),
 "chromium": (FORM.format("Chromium"), "chromium", lambda a: order(page())),
 "chain": ("/tmp/bench/files/number.txt contains a reading. Open it in Mousepad, multiply the reading by 17 in Galculator, type the result into the Name field of the order form that is open in Firefox, press Load price there and tell me the price.", "firefox-esr",
           lambda a: digits(page().get("name", "")) == "74562" and "37" in a),
}
RULE = "Do this on this Linux computer using only the cu tools (computer use). When finished, answer in one short sentence.\n\nTask: "

def reset(browser):
    box("pkill -f '[c]u --space'; sleep 1; rm -rf /tmp/bench; mkdir -p /tmp/bench/files /tmp/bench/home; cd /tmp/bench/files; echo 'The reading is 4386.' > number.txt; printf 'Dear team,\\nWe meet on Tuesday at noon.\\nBring the plan.\\n' > letter.txt")
    start = f"""env | grep -E '^(DISPLAY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR|HOME)=' | sed "s/=\\(.*\\)/='\\1'/; s/^/export /" > {SPACE}.new
python3 /repo/tests/web/serve.py 8950 /tmp/bench/web.json & {f"/target/release/cu open {browser} http://127.0.0.1:8950/ > /dev/null; sleep 2;" if browser else ""}
CU_USER_LOG=/tmp/bench/user.json python3 /repo/cross/tests/user_app.py 2>/dev/null & sleep 1.5; mv {SPACE}.new {SPACE}; wait"""
    subprocess.Popen(["docker", "exec", "-e", "HOME=/tmp/bench/home", o.container, "/target/release/cu", "--space", "--", "sh", "-c", start], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(0.5)
        if box(f"ls {SPACE} 2>/dev/null").strip(): return
    raise SystemExit("the space did not start")

def ask(model, prompt):
    docker, args = "docker", ["exec", "-i", o.container, "sh", "-c", JOIN]; out = tempfile.mktemp(); where = tempfile.mkdtemp()
    if model == "haiku":
        c = ["claude", "-p", RULE + prompt, "--model", "claude-haiku-5-5", "--effort", "medium", "--mcp-config", json.dumps({"mcpServers": {"cu": {"command": docker, "args": args}}}), "--strict-mcp-config", "--setting-sources", "", "--tools", "",
             "--allowedTools", "mcp__cu", "--output-format", "stream-json", "--verbose", "--max-turns", "40"]
    else:
        c = ["codex", "exec", "-m", "gpt-6-luna", "--skip-git-repo-check", "--ignore-user-config", "--json", "-s", "read-only", "-o", out, "-c", 'approval_policy="never"', "-c", 'mcp_servers.cu.command="docker"',
             "-c", f"mcp_servers.cu.args={json.dumps(args)}", "-c", 'mcp_servers.cu.default_tools_approval_mode="approve"', RULE + prompt]
    text = subprocess.run(c, capture_output=True, text=True, cwd=where, timeout=300, stdin=subprocess.DEVNULL).stdout
    ev = [json.loads(l) for l in text.splitlines() if l.startswith("{")]
    if model == "haiku":
        end = next((e for e in ev if e.get("type") == "result"), {}); u = end.get("usage", {})
        return text, end.get("result") or "", sum(b.get("type") == "tool_use" for e in ev if e.get("type") == "assistant" for b in e["message"]["content"]), sum(u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return text, open(out).read() if os.path.exists(out) else "", sum(e.get("type") == "item.completed" and e["item"].get("type") == "mcp_tool_call" for e in ev), next((e["usage"]["input_tokens"] for e in ev if e.get("type") == "turn.completed"), 0)

logs = os.path.splitext(o.out)[0] + "-logs"; os.makedirs(logs, exist_ok=True); rows = []
for run in range(o.runs):
    for task in (o.tasks or ",".join(TASKS)).split(","):
        for model in o.model:
            prompt, browser, ok = TASKS[task]; reset(browser); t = time.time()
            try: text, answer, calls, tokens = ask(model, prompt)
            except subprocess.TimeoutExpired: text, answer, calls, tokens = "", "(timed out)", 0, 0
            sec = time.time() - t; time.sleep(0.5); user = json.loads(box("cat /tmp/bench/user.json") or "{}")
            open(f"{logs}/{model}-{task}-{run}.jsonl", "w").write(text)
            rows.append(dict(model=model, task=task, run=run, ok=bool(ok(answer)), seconds=round(sec, 1), calls=calls, tokens_in=tokens, answer=answer[:300], user=user)); r = rows[-1]
            print(f"{model:6}{task:9}{'ok  ' if r['ok'] else 'FAIL'}{sec:6.1f}s {calls:3} calls {tokens:8} in  user lost focus {user.get('lost')}, stray text {user.get('text')!r}  {answer[:110]!r}", flush=True)
            json.dump(rows, open(o.out, "w"), indent=1)
box("pkill -f '[c]u --space'")
for m in o.model: r = [x for x in rows if x["model"] == m]; print(f"{m}: {sum(x['ok'] for x in r)}/{len(r)} passed, {sum(x['seconds'] for x in r):.0f} s, {sum(x['calls'] for x in r)} calls, {sum(x['tokens_in'] for x in r)} tokens in")
