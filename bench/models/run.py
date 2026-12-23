#!/usr/bin/env python3
"""Whole tasks by real models. Work is scored by what ended up on disk or in the app; a question by the answer.

    python3 bench/models/run.py --tool new=~/.cu/dev.sock --model haiku [--tasks calc,save] [--runs 1] --out results.json

Models: haiku = claude-haiku-5-5 (medium) through `claude -p`; luna = gpt-6-luna through `codex exec`.
Needs build/cu, build/CuFixture.app, build/CuTextEdit.app (tests/textedit.sh) and a running daemon per --tool.
Works in its own new folder, its own copy of TextEdit and a throwaway Chrome profile. It also uses and quits Calculator, System
Settings and Dictionary, so it does not start while one of them is open.
"""
import argparse, glob, json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = tempfile.mkdtemp(prefix="cu-bench-", dir=os.path.expanduser("~"))   # easy to find in Finder and save panels; deleted at the end
WORK = BASE + "/0"                              # a new one per task, so apps never show the last task's files
FIX, WEB, PORT = BASE + "-fixture.json", BASE + "-web.json", 8918

def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
def load(p):
    try: return json.load(open(p))
    except Exception: return {}
def rtf(p): return sh("textutil", "-convert", "txt", "-stdout", p).stdout

def reset(n):
    global WORK
    WORK = f"{BASE}/{n}"
    sh("pkill", "-x", "CuFixture"); sh("pkill", "-f", "cu-bench-chrome"); sh("pkill", "-x", "Calculator")
    sh("pkill", "-x", "System Settings"); sh("pkill", "-x", "Dictionary"); sh("pkill", "-f", "CuTextEdit.app")
    shutil.rmtree(BASE, ignore_errors=True); os.makedirs(WORK + "/files")
    for f in (FIX, WEB): os.path.exists(f) and os.remove(f)
    open(WORK + "/letter.txt", "w").write("Dear team,\nWe meet on Tuesday at noon.\nBring the plan.\n")
    open(WORK + "/number.txt", "w").write("The reading is 4386.\n")
    for m, v in (("jan", 1250), ("feb", 987), ("mar", 2431)): open(f"{WORK}/{m}.txt", "w").write(f"{m} total: {v}\n")
    open(WORK + "/files/a.txt", "w").write("a"); open(WORK + "/files/b.txt", "w").write("b")
    time.sleep(0.5); subprocess.run(["open", "-g", "--env", "CU_FIXTURE_LOG=" + FIX, ROOT + "/build/CuFixture.app"])
    subprocess.run(["open", "-g", "-F", "-a", ROOT + "/build/CuTextEdit.app"])
    subprocess.run(["open", "-a", "Finder"]); time.sleep(1.5)

def close_finder(sock):
    # Finder keeps a window on the parent folder when its folder is deleted.
    for title in ("files", os.path.basename(WORK), os.path.basename(BASE)):
        for _ in range(3):
            if sh(ROOT + "/build/cu", "act", "Finder", json.dumps([{"window": title}, {"key": "cmd+w"}]), env={**os.environ, "CU_SOCK": sock}).returncode: break

def chrome():
    subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--user-data-dir=/tmp/cu-bench-chrome", "--no-first-run",
                      "--no-default-browser-check", "--new-window", f"http://127.0.0.1:{PORT}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)

digits = lambda s: re.sub(r"[,\s‎]", "", s)
TASKS = {
 "calc": ("In Calculator, work out 48271 × 936 and tell me the result.", None, lambda a: "45181656" in digits(a)),
 "save": ("In CuTextEdit, make a new document that says exactly: Quarterly report draft. Save it with the name cu-report in the folder WORK/files.", None,
          lambda a: any("Quarterly report draft" in rtf(p) for p in glob.glob(WORK + "/files/cu-report*"))),
 "edit": ("Open WORK/letter.txt in CuTextEdit, change Tuesday to Friday, add a last line that says Regards, Sam and save the file.", None,
          lambda a: (lambda t: "on Friday at" in t and "Tuesday" not in t and t.strip().endswith("Regards, Sam") and "Bring the plan." in t)(open(WORK + "/letter.txt").read())),
 "form": ("In the app CuFixture: set the full name to Ada, turn on I agree, choose size Large, set the volume to about 40 and the count to 3. Then open the sheet, enter done in it and confirm.", None,
          lambda a: (lambda d: d["name"] == "Ada" and d["agree"] and d["size"] == "Large" and 37 <= d["volume"] <= 43 and d["count"] == 3 and d["status"] == "Confirmed done")(load(FIX))),
 "table": ("In the app CuFixture there is a long table. Select the row of Item 640 and tell me its value.", None, lambda a: load(FIX).get("row") == 640 and "473" in a),
 "wait": ("In the app CuFixture press Load Data, wait for it to finish and tell me what it loaded. Then use the right-click menu of the yellow Context Area to archive.", None,
          lambda a: "42" in a and load(FIX).get("status") == "Archived"),
 "web": ("In Google Chrome an order form is open. Fill it in: name Grace, email grace@example.com, country Brazil, gift wrap on, speed fast, comments: leave at door, quantity 5. Then place the order.", chrome,
         lambda a: (lambda d: d.get("name") == "Grace" and d.get("email") == "grace@example.com" and d.get("country") == "Brazil" and d.get("gift") and d.get("speed") == "fast" and "leave at door" in d.get("comments", "").lower() and d.get("qty") == "5" and d.get("submitted"))(load(WEB))),
 "canvas": ("The app CuFixture has a purple canvas that says CANVAS TARGET. Double-click on those words, then drag from the left part of the canvas to its right part.", None,
            lambda a: (lambda c: any(e["clicks"] == 2 and e["kind"] == "down" and e["y"] < 60 and e["x"] < 210 for e in c) and any(e["kind"] == "drag" for e in c) and [e for e in c if e["kind"] == "drag"][-1]["x"] - [e for e in c if e["kind"] == "drag"][0]["x"] > 80)(load(FIX).get("canvas", []))),
 "finder": ("In Finder, in the folder WORK/files, rename a.txt to renamed.txt and make a new folder there called Archive.", None,
            lambda a: os.path.exists(WORK + "/files/renamed.txt") and not os.path.exists(WORK + "/files/a.txt") and os.path.isdir(WORK + "/files/Archive")),
 "chain": ("WORK/number.txt contains a reading. Open it in CuTextEdit, multiply the reading by 17 in Calculator, and type the result into the Full name field of the app CuFixture.", None,
           lambda a: digits(load(FIX).get("name", "")) == "74562"),
 "settings": ("Use System Settings to find out which macOS version this Mac runs and what chip it has. Tell me both.", None, lambda a: sh("sw_vers", "-productVersion").stdout.strip() in a and "M4" in a),
 "lookup": ("Look up the word ephemeral in the Dictionary app and tell me what it means.", None, lambda a: re.search(r"\b(short|brief)\b[^.]*\b(time|lasting|lived|period|duration)|\b(last|lasting|time|lived)\b[^.]*\b(short|brief)|short-lived|transitory|fleeting", a.lower()) is not None),
 "merge": ("The folder WORK/ has jan.txt, feb.txt and mar.txt, each with a total. Read them in CuTextEdit, add the three totals up, then make a new CuTextEdit document that says: Quarter total: (the sum). Save it as summary in that same folder.", None,
           lambda a: any("Quarter total: 4668" in rtf(p).replace("4,668", "4668") for p in glob.glob(WORK + "/summary*"))),
}
RULE = "Do this on this Mac using only the cu tools (computer use). Do not use a shell, scripts or files directly. When finished, answer in one short sentence.\n\nTask: "

def haiku(sock, prompt, log):
    cfg = json.dumps({"mcpServers": {"cu": {"command": ROOT + "/build/cu", "args": ["mcp"], "env": {"CU_SOCK": sock}}}})
    r = sh("claude", "-p", RULE + prompt, "--model", "claude-haiku-5-5", "--effort", "medium", "--mcp-config", cfg, "--strict-mcp-config", "--setting-sources", "", "--tools", "",
           "--allowedTools", "mcp__cu", "--output-format", "stream-json", "--verbose", "--max-turns", "40", cwd=tempfile.mkdtemp(), timeout=300, stdin=subprocess.DEVNULL)
    open(log, "w").write(r.stdout + r.stderr)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    calls = sum(1 for e in ev if e.get("type") == "assistant" for b in e["message"]["content"] if b.get("type") == "tool_use")
    end = next((e for e in ev if e.get("type") == "result"), {})
    u = end.get("usage", {})
    return end.get("result") or "", calls, sum(u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")), u.get("output_tokens", 0)

def luna(sock, prompt, log):
    out = tempfile.mktemp()
    r = sh("codex", "exec", "-m", "gpt-6-luna", "--skip-git-repo-check", "--ignore-user-config", "--json", "-s", "read-only", "-o", out, "-c", 'approval_policy="never"',
           "-c", f'mcp_servers.cu.command="{ROOT}/build/cu"', "-c", 'mcp_servers.cu.args=["mcp"]', "-c", f'mcp_servers.cu.env.CU_SOCK="{sock}"', "-c", 'mcp_servers.cu.default_tools_approval_mode="approve"',
           RULE + prompt, cwd=tempfile.mkdtemp(), timeout=300, stdin=subprocess.DEVNULL)
    open(log, "w").write(r.stdout + r.stderr)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    calls = sum(1 for e in ev if e.get("type") == "item.completed" and e["item"].get("type") == "mcp_tool_call")
    u = next((e["usage"] for e in ev if e.get("type") == "turn.completed"), {})
    return (open(out).read() if os.path.exists(out) else ""), calls, u.get("input_tokens", 0), u.get("output_tokens", 0)

p = argparse.ArgumentParser(); p.add_argument("--tool", action="append", required=True); p.add_argument("--model", action="append", required=True)
p.add_argument("--tasks", default=",".join(TASKS)); p.add_argument("--runs", type=int, default=1); p.add_argument("--out", required=True)
o = p.parse_args(); logs = os.path.splitext(o.out)[0] + "-logs"; os.makedirs(logs, exist_ok=True); rows = []
busy = [x for x in ("Calculator", "System Settings", "Dictionary") if sh("pgrep", "-x", x).returncode == 0]
if busy or '"files"' in sh(ROOT + "/build/cu", "state", "Finder", env={**os.environ, "CU_SOCK": os.path.expanduser(o.tool[0].split("=")[1])}).stdout:
    os.rmdir(BASE); sys.exit("not started, because these are yours and would be closed: " + (", ".join(busy) or "a Finder window called files"))
web = subprocess.Popen([sys.executable, ROOT + "/tests/web/serve.py", str(PORT), WEB], stderr=subprocess.DEVNULL)
try:
    for run in range(o.runs):
        for task in o.tasks.split(","):
            for spec in (o.tool if run % 2 == 0 else o.tool[::-1]):   # alternate the order so load and warm-up even out
                for model in o.model:
                    tool, sock = spec.split("="); prompt, setup, ok = TASKS[task]; reset(f"{int(time.time()) % 100000}"); prompt = prompt.replace("WORK/", WORK + "/"); setup and setup()
                    t = time.time()
                    try: answer, calls, tin, tout = globals()[model](os.path.expanduser(sock), prompt, f"{logs}/{model}-{tool}-{task}-{run}.jsonl")
                    except subprocess.TimeoutExpired: answer, calls, tin, tout = "(timed out)", 0, 0, 0
                    sec = time.time() - t; time.sleep(0.7)
                    try: good = bool(ok(answer))
                    except Exception as e: good = False; answer += f" [{e!r}]"
                    close_finder(os.path.expanduser(sock))
                    rows.append(dict(model=model, tool=tool, task=task, run=run, ok=good, seconds=round(sec, 1), calls=calls, tokens_in=tin, tokens_out=tout, answer=answer[:300]))
                    print(f"{model:6}{tool:6}{task:8}{'ok  ' if good else 'FAIL'}{sec:6.1f}s {calls:3} calls {tin:8} in {tout:6} out  {answer[:110]!r}", flush=True)
                    json.dump(rows, open(o.out, "w"), indent=1)
finally:
    web.terminate(); sh("pkill", "-f", "cu-bench-chrome"); sh("pkill", "-x", "CuFixture"); sh("pkill", "-f", "CuTextEdit.app"); shutil.rmtree(BASE, ignore_errors=True)
    for f in (FIX, WEB): os.path.exists(f) and os.remove(f)
for m in o.model:
    for spec in o.tool:
        r = [x for x in rows if x["model"] == m and x["tool"] == spec.split("=")[0]]
        if r: print(f"{m} {spec.split('=')[0]}: {sum(x['ok'] for x in r)}/{len(r)} passed, {sum(x['seconds'] for x in r):.0f} s, {sum(x['calls'] for x in r)} calls, {sum(x['tokens_in'] for x in r)} tokens in")
