#!/usr/bin/env python3
"""Generate BENCHMARKS.md + charts from verify-final JSONs. Run from repo root.
v2: proper warm-protocol 3-way test is the headline; earlier suites retained
as raw evidence only (their cold-start/driver artifacts superseded)."""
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

def apps_map(d):
    a = d["apps"]
    if isinstance(a, list): return {x["name"]: x for x in a}
    return a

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

aside = load("verify-final/aside-results.json")
core = load("verify-final/coreuse-results.json")
agent = load("verify-final/agentdesktop-results.json")
A, C, G = apps_map(aside), apps_map(core), apps_map(agent)
apps = list(A.keys())
grouped(apps,
        [[A[a]["wall_ms"]/1000 for a in apps], [C[a]["wall_ms"]/1000 for a in apps], [G[a]["wall_ms"]/1000 for a in apps]],
        ["aside (munim)", "coreuse", "agent-desktop"], [C_ASIDE, C_COREUSE, C_AGENT],
        "Proper 3-way test — wall time per app (lower is better)", "wall-3way.png")

def med(d, *keys):
    m = d.get("medians", {})
    for k in keys:
        if k in m: return m[k]
    return None

cats = [("snapshot", ("snapshot", "get_app_state", "desktop_snapshot")),
        ("click", ("click", "desktop_click")),
        ("press", ("press", "press_key", "desktop_press")),
        ("set_value", ("set_value", "desktop_set_value")),
        ("type", ("type_text", "desktop_type", "type"))]
grouped([c[0] for c in cats],
        [[med(aside, *c[1]) for c in cats], [med(core, *c[1]) for c in cats], [med(agent, *c[1]) for c in cats]],
        ["aside", "coreuse", "agent-desktop"], [C_ASIDE, C_COREUSE, C_AGENT],
        "Median latency by operation — proper 3-way test (log scale)", "medians-3way.png", ylabel="ms", log=True)

def micro_med(d, *subs):
    m = d.get("micro")
    if isinstance(m, dict):
        for k, v in m.items():
            if all(s in k for s in subs): return v.get("median_ms", v.get("median"))
    elif isinstance(m, list):
        for x in m:
            if all(s in x.get("name", "") for s in subs): return x.get("median_ms", x.get("median"))
    return None

micro_rows_spec = [
    ("snapshot Calculator (default)", "get_app_state_calculator", "get_app_state_calculator", "desktop_snapshot"),
    ("click Calculator digit (by ref/match)", "click_calculator_digit", "click_calculator_digit", "desktop_click"),
    ("press Return frontmost Calculator", "press_return_calculator", "press_return_calculator", "desktop_press"),
    ("set_value TextEdit text area", "set_value_textedit", "set_value_textedit", "desktop_set_value"),
    ("type 20 chars TextEdit", "type_text_textedit", "type_text_textedit", "desktop_type"),
]
def micro_dict_med(d, key):
    m = d.get("micro", {})
    v = m.get(key) if isinstance(m, dict) else None
    return v.get("median_ms", v.get("median")) if isinstance(v, dict) else None
micro_rows = []
for label, ka, kc, ag_sub in micro_rows_spec:
    micro_rows.append(f"| {label} | {micro_dict_med(aside, ka)} | {micro_dict_med(core, kc)} | {micro_med(agent, ag_sub)} |")

def ms(v): return f"{v/1000:.1f}s" if v and v >= 1000 else f"{v:.0f}ms"

rows = "\n".join(
    f"| {a} | {'✅' if A[a]['pass'] else '❌'} {ms(A[a]['wall_ms'])} | {A[a]['calls']} | "
    f"{'✅' if C[a]['pass'] else '❌'} {ms(C[a]['wall_ms'])} | {C[a]['calls']} | "
    f"{'✅' if G[a]['pass'] else '❌'} {ms(G[a]['wall_ms'])} | {G[a]['calls']} |" for a in apps)

ta, tc, tg = aside["totals"], core["totals"], agent["totals"]
md = f"""# Benchmarks — coreuse vs aside vs agent-desktop

Generated from the committed result files by [`bench/make_benchmarks.py`](bench/make_benchmarks.py).
Primary evidence: the proper warm-protocol three-way test in [`verify-final/`](verify-final/)
(warm-up pass discarded, fresh restart, recorded pass, micro-medians, every >5s call
investigated). Earlier suites (10-app harness, 20-app verification, 2-way) are retained
as raw evidence under [`bench/`](bench/), [`verify-20/`](verify-20/), [`verify-2way/`](verify-2way/)
but are **superseded** below — their cold-start/driver artifacts produced misleading
cliff numbers that this protocol was designed to remove.

## Headline (proper 3-way test, same 10 tasks for every server)

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| aside (munim-computer-use 0.17.0) | 9/10 | {ms(ta['total_wall_ms'])} | {ta['total_calls']} | {med(aside,'snapshot')}ms | {med(aside,'click')}ms | {med(aside,'launch_app')}ms steady-state* |
| **coreuse 1.0.0** | **10/10** | **{ms(tc['total_wall_ms_apps_sum'])}** | **{tc['total_calls']}** | **{med(core,'snapshot')}ms** | **{med(core,'click')}ms** | {med(core,'launch_app')}ms |
| agent-desktop 1.4.0 | 9/10 | **{ms(tg['total_wall_ms'])}** | {tg['total_calls']} | {med(agent,'snapshot')}ms | {med(agent,'click')}ms | **{med(agent,'launch')}ms** |

\\* Aside's launch is bimodal: steady-state/already-running launches median {med(aside,'launch_app')}ms,
but five first-launches-per-app in the recorded pass took **26.3–29.4s each** (server-internal
wait; immediate retries report "already running" in 18–47ms). Those five cliffs sum to
140.6s of aside's {ms(ta['total_wall_ms'])} total. Warm-up did not wash them out — the process
restart before recording re-arms them. Excluding first-launch cliffs (hypothetical, not the
recorded result), aside's recorded wall would be ~36.6s. Full outlier report:
[`verify-final/VERDICT_FINAL.md`](verify-final/VERDICT_FINAL.md).

Ranking for headless background agent work: **1) coreuse** (only 10/10, cheapest snapshots),
**2) agent-desktop** (fastest total wall, tightest tail, dearer per call, no background
modifier chords by design), **3) aside** (cheapest steady-state primitives, destroyed by
first-launch cliffs; Reminders Today rejected as covered).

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

## Proper three-way results (per app)

![Proper 3-way wall times](benchmarks-assets/wall-3way.png)

| App | aside | calls | coreuse | calls | agent-desktop | calls |
|---|---|---|---|---|---|---|
{rows}
| **Total** | **{ta['pass_count']}/10 · {ms(ta['total_wall_ms'])}** | **{ta['total_calls']}** | **{tc['pass_count']}/10 · {ms(tc['total_wall_ms_apps_sum'])}** | **{tc['total_calls']}** | **{tg['pass_count']}/10 · {ms(tg['total_wall_ms'])}** | **{tg['total_calls']}** |

Failures: aside Reminders (Today rejected covered/out-of-view, nothing pressed);
agent-desktop Reminders (`POLICY_DENIED` — Today node exposes only RightClick headless);
coreuse: none.

## Median latencies (recorded pass)

![Median latencies](benchmarks-assets/medians-3way.png)

| Operation median | aside | coreuse | agent-desktop |
|---|---|---|---|
| snapshot / state | {med(aside,'snapshot')}ms | {med(core,'snapshot')}ms | {med(agent,'snapshot')}ms |
| click | {med(aside,'click')}ms | {med(core,'click')}ms | {med(agent,'click')}ms |
| launch (steady-state) | {med(aside,'launch_app')}ms* | {med(core,'launch_app')}ms | {med(agent,'launch')}ms |
| press_key | {med(aside,'press')}ms | {med(core,'press_key')}ms | {med(agent,'press')}ms |
| set_value | {med(aside,'set_value')}ms | {med(core,'get_app_state') and med(core,'set_value')}ms (n=1) | {med(agent,'set_value')}ms |
| type_text / type | {med(aside,'type_text')}ms | {med(core,'type_text')}ms | {med(agent,'type')}ms |

\\* Aside launch median excludes its bimodal first-launch cliffs (26–29s each, see headline).

## Micro-benchmarks (7 reps each, medians in ms)

| Micro | aside | coreuse | agent-desktop |
|---|---|---|---|
{chr(10).join(micro_rows)}

Caveat: coreuse's snapshot/click micro cells use its default cached/match path
(recorded force-fresh medians above are the comparable figures). Agent-desktop's first
snapshot micro rep was 2346ms (cold), the rest ~213–223ms.

## Background operation

Independent background audit (tester + concurrent watcher, Chrome sentinel, frontmost
asserted every ~250ms): coreuse fully background on **16/20 apps**, 19/20 tasks
([`verify-bg2/VERDICT_BG.md`](verify-bg2/VERDICT_BG.md)). The 3 steals found there
(TextEdit close-window fallback, Terminal/Notes `cmd+n` new-window activation) were
fixed afterwards (dialog-aware `close_window`, opt-in-only activate tier,
AXFrontmost-based frontmost-restore guard) and verified locally: `cmd+n` behind Finder
returns `via=events+front-restored` with frontmost unchanged at every sample.

## Methodology & caveats

- **Warm protocol:** each server got an unrecorded warm-up pass, a fresh process restart,
  then the recorded pass; micro-medians are 7 reps. Medians only, never means.
- **Outlier rule:** every recorded call >5s was retried once and classified
  (cold launch / server-internal wait / load). Aside's cliffs classify as
  cold-launch/server-internal-wait on retry evidence; the internal mechanism was not
  directly observed inside the server.
- **Drivers differ where a server lacks a capability** (agent-desktop batch fallbacks for
  background chords, coreuse force-fresh read-backs, aside cmd+q quits): per-app walls are
  end-to-end task outcomes including those fallbacks.
- **Terminal is protocol-level** (snapshot windows≥1; AX cannot read shell output in
  aside/agent-desktop drivers; coreuse additionally query-matches scrollback).
- Call counts are not like-for-like where batch/match features exist.

## Reproduce

```bash
python3 verify-final/bench_aside_final.py        # aside (needs aside binary on PATH)
python3 verify-final/bench_coreuse_final.py      # coreuse (~/.local/bin/coreuse)
python3 verify-final/bench_agentdesktop_final.py # agent-desktop (npm install -g agent-desktop)
python3 bench/make_benchmarks.py                 # regenerates this file + charts
```

Superseded suites retained as raw evidence: [`bench/`](bench/) (10-app harness),
[`verify-20/`](verify-20/) (20-app, aside launch cliffs dominate — superseded by the
proper test above), [`verify-2way/`](verify-2way/) (coreuse vs agent-desktop, snapshot
median refuted at magnitude by the proper test: 1830ms → 245ms with interactive-only).
"""
with open(os.path.join(ROOT, "BENCHMARKS.md"), "w") as f: f.write(md)
print("wrote BENCHMARKS.md (v2 proper 3-way)")
