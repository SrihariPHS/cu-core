#!/usr/bin/env python3
"""Generate BENCHMARKS.md + charts. Primary data: verify-v2 (coreuse vs
agent-desktop re-audit after speed fixes). Historical proper 3-way totals
from verify-final/ are summarized compactly. Run from repo root."""
import json, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "benchmarks-assets")
os.makedirs(ASSETS, exist_ok=True)
C_COREUSE = "#7C5CFC"; C_ASIDE = "#9AA3AD"; C_AGENT = "#2E9BD6"

def load(p):
    with open(os.path.join(ROOT, p)) as f: return json.load(f)

def grouped(apps, series, labels, colors, title, fname, ylabel="seconds", log=False):
    n = len(series); w = 0.8 / n
    fig, ax = plt.subplots(figsize=(11, 4.4))
    for si, (vals, lab, col) in enumerate(zip(series, labels, colors)):
        ax.bar([i + (si - (n - 1) / 2) * w for i in range(len(apps))], vals, w, label=lab, color=col)
    ax.set_xticks(range(len(apps))); ax.set_xticklabels(apps, rotation=38, ha="right", fontsize=8)
    ax.set_ylabel(ylabel); ax.set_title(title, fontsize=11, weight="bold")
    if log: ax.set_yscale("log")
    ax.grid(axis="y", alpha=0.25); ax.legend(frameon=False, fontsize=9)
    plt.tight_layout(); plt.savefig(os.path.join(ASSETS, fname), dpi=170); plt.close()

def apps_map(d):
    a = d["apps"]
    return {x["name"]: x for x in a} if isinstance(a, list) else a

def med(d, *keys):
    m = d.get("medians", {})
    for k in keys:
        if k in m: return m[k]
    return None

def micro_med(d, *subs_list):
    m = d.get("micro")
    # dict form (coreuse/aside proper): keyed by micro name
    if isinstance(m, dict):
        for k, v in m.items():
            if any(all(s in k for s in subs) for subs in subs_list):
                return v.get("median_ms", v.get("median"))
    elif isinstance(m, list):
        for x in m:
            if any(all(s in x.get("name", "") for s in subs) for subs in subs_list):
                return x.get("median_ms", x.get("median"))
    return None

core2 = load("verify-v2/coreuse-results.json")
agent2 = load("verify-v2/agentdesktop-results.json")
C2, G2 = apps_map(core2), apps_map(agent2)
apps = list(C2.keys())
grouped(apps,
        [[C2[a]["wall_ms"]/1000 for a in apps], [G2[a]["wall_ms"]/1000 for a in apps]],
        ["coreuse", "agent-desktop"], [C_COREUSE, C_AGENT],
        "Re-audit v2 — wall time per app (lower is better)", "wall-v2.png")

cats = [("snapshot", ("get_app_state", "snapshot", "desktop_snapshot")),
        ("click", ("click", "desktop_click")),
        ("launch", ("launch_app", "launch", "desktop_launch")),
        ("press", ("press_key", "press", "desktop_press")),
        ("set_value", ("set_value", "desktop_set_value")),
        ("type", ("type_text", "type", "desktop_type"))]
grouped([c[0] for c in cats],
        [[med(core2, *c[1]) for c in cats], [med(agent2, *c[1]) for c in cats]],
        ["coreuse", "agent-desktop"], [C_COREUSE, C_AGENT],
        "Median latency by operation — re-audit v2 (log scale)", "medians-v2.png", ylabel="ms", log=True)

tc2, tg2 = core2["totals"], agent2["totals"]
aside_hist = load("verify-final/aside-results.json")["totals"]

micro_spec = [
    ("snapshot Calculator (default)", [("get_app_state_calculator",)], [("desktop_snapshot",)]),
    ("click Calculator digit (by ref/match)", [("click_calculator_digit",)], [("desktop_click",)]),
    ("press Return frontmost Calculator", [("press_return_calculator",)], [("desktop_press",)]),
    ("set_value TextEdit text area", [("set_value_textedit",)], [("desktop_set_value",)]),
    ("type 20 chars TextEdit", [("type_text_textedit",)], [("desktop_type",)]),
]
micro_rows = []
for label, csubs, asubs in micro_spec:
    micro_rows.append(f"| {label} | {micro_med(core2, *csubs)} | {micro_med(agent2, *asubs)} |")

def ms(v): return f"{v/1000:.1f}s" if v and v >= 1000 else f"{v:.0f}ms"

rows = "\n".join(
    f"| {a} | {'✅' if C2[a]['pass'] else '❌'} {ms(C2[a]['wall_ms'])} | {C2[a]['calls']} | "
    f"{'✅' if G2[a]['pass'] else '❌'} {ms(G2[a]['wall_ms'])} | {G2[a]['calls']} |" for a in apps)

md = f"""# Benchmarks — coreuse vs agent-desktop (aside historical)

Generated from the committed result files by [`bench/make_benchmarks.py`](bench/make_benchmarks.py).
Primary evidence: the re-audit after coreuse's speed fixes ([`verify-v2/`](verify-v2/)) —
strictly sequential subagents, warm-up pass discarded, fresh restart, recorded pass,
7-rep micro-medians, every >5s call investigated. Earlier suites are retained as raw
evidence ([`verify-final/`](verify-final/), [`verify-20/`](verify-20/), [`bench/`](bench/))
but superseded below.

## Headline (re-audit v2, same 10 tasks for both servers)

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| **coreuse 1.0.0** | **10/10** | {ms(tc2['total_wall_ms_apps_sum'])} | **{tc2['total_calls']}** | **{med(core2,'snapshot','get_app_state')}ms** | **{med(core2,'click')}ms** | {med(core2,'launch_app')}ms |
| agent-desktop 1.4.0 | 9/10 | **{ms(tg2['total_wall_ms'])}** | **{tg2['total_calls']}** | {med(agent2,'snapshot','desktop_snapshot')}ms | {med(agent2,'click','desktop_click')}ms | **{med(agent2,'launch','desktop_launch')}ms** |

Coreuse is the only server passing everything (agent-desktop's Reminders Today click is
`POLICY_DENIED` headless) and wins the snapshot→act loop medians; agent-desktop wins total
wall and launch (its launches return at first window; coreuse cold launches under load
ran hotter in this run — see caveats). Full verdict: [`verify-v2/VERDICT_V2.md`](verify-v2/VERDICT_V2.md).

Historical aside (munim) proper-test totals, for context: 9/10 · {ms(aside_hist['total_wall_ms'])} ·
{aside_hist['total_calls']} calls — its total is dominated by five reproducible 26–29s
first-launch-per-app server-internal waits (already-running retries: 18–47ms); steady-state
primitives are fast (snapshot 40ms, press 11ms). Aside was dropped from re-audit scope at
the maintainer's request. Raw data: [`verify-final/`](verify-final/).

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

## Re-audit v2 results (per app)

![Re-audit v2 wall times](benchmarks-assets/wall-v2.png)

| App | coreuse | calls | agent-desktop | calls |
|---|---|---|---|---|
{rows}
| **Total** | **{tc2['pass_count']}/10 · {ms(tc2['total_wall_ms_apps_sum'])}** | **{tc2['total_calls']}** | **{tg2['pass_count']}/10 · {ms(tg2['total_wall_ms'])}** | **{tg2['total_calls']}** |

## Median latencies (recorded pass)

![Median latencies v2](benchmarks-assets/medians-v2.png)

| Operation median | coreuse | agent-desktop |
|---|---|---|
| snapshot / state | {med(core2,'get_app_state','snapshot')}ms | {med(agent2,'snapshot','desktop_snapshot')}ms |
| click | {med(core2,'click')}ms | {med(agent2,'click','desktop_click')}ms |
| launch | {med(core2,'launch_app')}ms | {med(agent2,'launch','desktop_launch')}ms |
| press | {med(core2,'press_key','press')}ms | {med(agent2,'press','desktop_press')}ms |
| set_value | {med(core2,'set_value')}ms (low-n) | {med(agent2,'set_value','desktop_set_value')}ms |
| type | {med(core2,'type_text','type')}ms (low-n) | {med(agent2,'type','desktop_type')}ms (low-n) |

## Micro-benchmarks (7 reps each, medians in ms, excluded from walls)

| Micro | coreuse | agent-desktop |
|---|---|---|
{chr(10).join(micro_rows)}

Note: coreuse micro snapshot/click measure its default cached/match path; recorded-pass
force-fresh medians above are the comparable cross-server figures.

## Background operation

Independent background audit (tester + concurrent watcher, Chrome sentinel, frontmost
asserted every ~250ms): coreuse fully background on **16/20 apps**, 19/20 tasks
([`verify-bg2/VERDICT_BG.md`](verify-bg2/VERDICT_BG.md)). The 3 steals found there
(TextEdit close-window fallback, Terminal/Notes `cmd+n` new-window activation) were fixed
afterwards (dialog-aware `close_window`, opt-in-only activate tier, AXFrontmost-based
frontmost-restore guard) and verified locally: `cmd+n` behind Finder now returns
`via=events+front-restored` with frontmost unchanged at every sample.

## Methodology & caveats

- **Warm protocol:** unrecorded warm-up pass, fresh server restart, recorded pass;
  medians only (never means); every >5s call retried once and classified.
- **Machine load:** the v2 coreuse run recorded loadavg ≈44 at outlier investigation;
  its launch/wall numbers may be load-inflated (agent-desktop load not recorded).
- **Drivers differ where a server lacks a capability** (agent-desktop batch fallbacks for
  background chords, coreuse force-fresh read-backs): per-app walls are end-to-end task
  outcomes including those fallbacks. Call counts are not like-for-like where
  batch/match features exist (identical totals here: 64 vs 64).
- **Terminal is protocol-level** (snapshot windows≥1; coreuse additionally query-matches
  scrollback text).
- Background-audit pass = task objective met **and** zero frontmost steals in the app's
  window (watcher samples every ~250ms).

## Reproduce

```bash
python3 verify-v2/bench_coreuse_v2.py          # coreuse (~/.local/bin/coreuse)
python3 verify-v2/bench_agentdesktop_v2.py     # agent-desktop (npm install -g agent-desktop)
python3 bench/make_benchmarks.py               # regenerates this file + charts
```

Superseded raw evidence retained: [`verify-final/`](verify-final/) (proper 3-way),
[`verify-20/`](verify-20/) (20-app), [`bench/`](bench/) (10-app harness + micro),
[`verify-bg2/`](verify-bg2/) (background audit).
"""
with open(os.path.join(ROOT, "BENCHMARKS.md"), "w") as f: f.write(md)
print("wrote BENCHMARKS.md v3 (re-audit v2 primary)")
