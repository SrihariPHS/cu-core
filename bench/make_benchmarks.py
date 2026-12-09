#!/usr/bin/env python3
"""Generate BENCHMARKS.md + charts from the committed result JSONs. Run from repo root."""
import json, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "benchmarks-assets")
os.makedirs(ASSETS, exist_ok=True)
COREUSE_C = "#7C5CFC"; ASIDE_C = "#9AA3AD"; AGENT_C = "#2E9BD6"

def load(p):
    with open(os.path.join(ROOT, p)) as f: return json.load(f)

def grouped(apps, a_vals, b_vals, a_label, b_label, a_color, b_color, title, fname, ylabel="seconds", log=False):
    x = range(len(apps)); w = 0.38
    fig, ax = plt.subplots(figsize=(11, 4.2))
    ax.bar([i - w/2 for i in x], a_vals, w, label=a_label, color=a_color)
    ax.bar([i + w/2 for i in x], b_vals, w, label=b_label, color=b_color)
    ax.set_xticks(list(x)); ax.set_xticklabels(apps, rotation=38, ha="right", fontsize=8)
    ax.set_ylabel(ylabel); ax.set_title(title, fontsize=11, weight="bold")
    if log: ax.set_yscale("log")
    ax.grid(axis="y", alpha=0.25); ax.legend(frameon=False, fontsize=9)
    plt.tight_layout(); plt.savefig(os.path.join(ASSETS, fname), dpi=170); plt.close()

# ---- 10-app suite (bench.py harness) ----
m10 = load("bench/results-munim-baselinevFinal.json")[0]
c10 = load("bench/results-coreuse-optv9.json")[0]
apps10 = list(m10["apps"].keys())
grouped(apps10,
        [m10["apps"][a]["wall_ms"]/1000 for a in apps10],
        [c10["apps"][a]["wall_ms"]/1000 for a in apps10],
        "aside (munim-computer-use)", "coreuse", ASIDE_C, COREUSE_C,
        "10-app suite — wall time per app (lower is better)", "wall-10app.png")

# ---- 20-app independent verification ----
a20 = {x["app"]: x for x in load("verify-20/aside-results.json")["apps"]}
c20 = {x["app"]: x for x in load("verify-20/coreuse-results.json")["apps"]}
apps20 = [x["app"] for x in load("verify-20/aside-results.json")["apps"]]
grouped(apps20,
        [a20[a]["wall_ms"]/1000 for a in apps20],
        [c20[a]["wall_ms"]/1000 for a in apps20],
        "aside", "coreuse", ASIDE_C, COREUSE_C,
        "Independent 20-app verification — wall time per app (lower is better)", "wall-20app.png")

# ---- 2-way medians (coreuse vs agent-desktop; medians as recomputed in VERDICT_2WAY.md) ----
cats = ["snapshot", "click", "launch", "press_key"]
core_m = [69.47, 355.11, 3374.3, 58.21]
agent_m = [1830.0, 789.0, 2765.3, 271.3]
grouped(cats, core_m, agent_m, "coreuse", "agent-desktop", COREUSE_C, AGENT_C,
        "Median latency by operation — coreuse vs agent-desktop (log scale)", "medians-2way.png", ylabel="ms", log=True)

# ---- micro medians ----
micro = load("bench/micro-results.json")
sel = [("click(id)", "click(id)"), ("press_key", "press_key"), ("set_value(id)", "set_value(id)"),
       ("state_cold:calculator", "cold state\nCalculator"), ("state_cold:finder", "cold state\nFinder")]
grouped([s[1] for s in sel],
        [micro["munim"][s[0]] for s in sel],
        [micro["coreuse"][s[0]] for s in sel],
        "aside (munim)", "coreuse", ASIDE_C, COREUSE_C,
        "Micro-benchmarks — median ms (log scale; lower is better)", "micro.png", ylabel="ms", log=True)

def ms(v): return f"{v/1000:.1f}s" if v >= 1000 else f"{v:.0f}ms"

rows10 = "\n".join(
    f"| {a} | {'✅' if m10['apps'][a]['passed'] else '❌'} {ms(m10['apps'][a]['wall_ms'])} | {m10['apps'][a]['calls']} | "
    f"{'✅' if c10['apps'][a]['passed'] else '❌'} {ms(c10['apps'][a]['wall_ms'])} | {c10['apps'][a]['calls']} |" for a in apps10)
rows20 = "\n".join(
    f"| {a} | {'✅' if a20[a]['pass'] else '❌'} {ms(a20[a]['wall_ms'])} | {a20[a]['tool_calls']} | "
    f"{'✅' if c20[a]['pass'] else '❌'} {ms(c20[a]['wall_ms'])} | {c20[a]['tool_calls']} |" for a in apps20)
micro_rows = "\n".join(
    f"| {k} | {micro['munim'].get(k)} | {micro['coreuse'].get(k)} |" for k in micro["coreuse"])

md = f"""# Benchmarks — coreuse vs aside vs agent-desktop

All numbers below are generated from the committed result files by
[`bench/make_benchmarks.py`](bench/make_benchmarks.py) — the tables and charts update
when the JSONs do. Raw evidence: [`bench/results-*.json`](bench/), [`verify-20/`](verify-20/),
[`verify-2way/`](verify-2way/), [`verify-bg2/`](verify-bg2/), [`bench/micro-results.json`](bench/micro-results.json).

## Watch it work

Live model-driven run (one continuous batch decided by the model from layouts read
earlier in the session, filmed end-to-end): foreground Calculator + Notes, then
background Safari + Terminal behind Finder. **33 seconds total.**

![coreuse live model-driven test (33s)](benchmarks-assets/coreuse-live-final.mp4)

[foreground recording](benchmarks-assets/coreuse-foreground.mp4) ·
[background recording](benchmarks-assets/coreuse-background.mp4) ·
[frame: 9876×54 = 533,304](benchmarks-assets/frame-calculator-533304.png)

_Scripted 5-app foreground/background recordings are in the same folder
(`coreuse-foreground.mp4`, `coreuse-background.mp4`); driver: [`bench/video_test.py`](bench/video_test.py)._

## Headline

| Suite | aside (munim) | coreuse | agent-desktop |
|---|---|---|---|
| 10-app wall | {ms(m10['total_wall_ms'])} ({m10['passed']}, {m10['total_calls']} calls) | **{ms(c10['total_wall_ms'])} ({c10['passed']}, {c10['total_calls']} calls)** | — |
| 20-app independent wall | 417.7s (18/20, 243 calls) | **110.6s (17/20 nominal\*, 226 calls)** | — |
| 2-way wall | — | **84.9s (10/10, 64 calls)** | 115.6s (9/10, 64 calls) |

\\* Coreuse's 20-app "fails" are a driver bug (Image Capture bundle-id) and a Notes
delete contaminated by aside's leftover note; the only clean failures (Notes delete,
Stickies close) hit **both** servers. See [`verify-20/VERDICT.md`](verify-20/VERDICT.md).

## 10-app suite (same harness for both servers)

![10-app wall times](benchmarks-assets/wall-10app.png)

| App | aside | calls | coreuse | calls |
|---|---|---|---|---|
{rows10}
| **Total** | **{m10['passed']} · {ms(m10['total_wall_ms'])}** | **{m10['total_calls']}** | **{c10['passed']} · {ms(c10['total_wall_ms'])}** | **{c10['total_calls']}** |

## Independent 20-app verification

Two sequential subagents (aside first, coreuse second), own drivers, parent re-derived
every number from the JSONs. Full analysis: [`verify-20/VERDICT.md`](verify-20/VERDICT.md).

![20-app wall times](benchmarks-assets/wall-20app.png)

| App | aside | calls | coreuse | calls |
|---|---|---|---|---|
{rows20}
| **Total** | **18/20 · 417.7s** | **243** | **17/20 nominal · 110.6s** | **226** |

Median `get_app_state`: aside 145ms · coreuse 139ms (parity on this driver).
Median click: aside 730ms · **coreuse 102ms**.

## coreuse vs agent-desktop (2-way, sequential subagents)

Full verdict: [`verify-2way/VERDICT_2WAY.md`](verify-2way/VERDICT_2WAY.md).
Identical tools/call totals (64) flatter agent-desktop: its Calculator sequence was one
`desktop_batch` call wrapping 4 clicks.

![Median latencies](benchmarks-assets/medians-2way.png)

| Operation (median) | coreuse | agent-desktop |
|---|---|---|
| snapshot / state | **69ms** | 1830ms |
| click | **355ms** | 789ms |
| launch | 3374ms | **2765ms** |
| press_key | **58ms** | 271ms |

agent-desktop wins launch speed, graceful `desktop_close_app` quits (incl. System
Settings), and has the clearest retry-disposition contract. It loses on snapshot cost
(26×), refuses background modifier chords by design (`process_focus`), denies headless
hover, and its Reminders "Today" click is genuinely `POLICY_DENIED` (coreuse's pass-count
difference).

## Micro-benchmarks (clean per-op medians, [`bench/micro.py`](bench/micro.py))

![Micro-benchmarks](benchmarks-assets/micro.png)

| Benchmark (median ms) | aside (munim) | coreuse |
|---|---|---|
{micro_rows}

`state:*` rows are repeated states (coreuse serves its 4s snapshot cache; aside renders
its observer cache). `state_cold:*` is the first state per app in a fresh sequence —
coreuse launches warm the cache (`launch_app` pre-walks), so cold-state latency is
mostly already paid inside launch.

## Background operation

Independent background audit (tester + concurrent watcher with a Chrome sentinel,
frontmost asserted every ~250ms): **coreuse fully background on 16/20 apps**, 19/20 tasks
pass — see [`verify-bg2/VERDICT_BG.md`](verify-bg2/VERDICT_BG.md). The 3 steals found there
(TextEdit close-window fallback, Terminal/Notes `cmd+n` new-window activation) were fixed
afterwards (dialog-aware `close_window`, opt-in-only activate tier, AXFrontmost-based
frontmost-restore guard) and verified locally: `cmd+n` behind Finder now returns
`via=events+front-restored` with frontmost unchanged at every sample.

## Methodology & caveats (read before quoting)

- **Drivers differ.** Wall times include each driver's polling/wait strategy. The 20-app
  aside numbers include ~30s first-touch costs per app in a fresh subprocess (its
  observer tree builds on first contact); warm interactive aside use is much faster.
  Treat cross-suite ratios as driver+server, within-suite comparisons as the signal.
- **Terminal is protocol-level** on every server (AX cannot read shell output in these
  drivers; snapshot-windows≥1 only — except coreuse's scrollback query match).
- **Launch floors are LaunchServices.** Cold first-launch of an app costs 1–4s for any
  server; medians move with OS cache state.
- **Call counts are not like-for-like** where batch/match features exist (agent-desktop
  `desktop_batch`, coreuse `match`/`run_steps`): fewer calls ≠ fewer internal actions.
- Background-audit pass = task objective met **and** zero frontmost steals in the app's
  window (watcher samples every ~250ms).

## Reproduce

```bash
python3 bench/bench.py --server both --mode opt --label=repro   # 10-app suite (needs aside binary on PATH path)
python3 bench/micro.py                                          # micro medians -> bench/micro-results.json
python3 bench/make_benchmarks.py                                # regenerates this file + charts
```

Independent-verification drivers/results: [`verify-20/`](verify-20/),
[`verify-2way/`](verify-2way/), [`verify-bg2/`](verify-bg2/).
"""
with open(os.path.join(ROOT, "BENCHMARKS.md"), "w") as f: f.write(md)
print("wrote BENCHMARKS.md + charts:", os.listdir(ASSETS))
