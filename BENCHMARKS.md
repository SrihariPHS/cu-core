# Benchmarks — coreuse vs aside vs agent-desktop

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
| aside (munim-computer-use 0.17.0) | 9/10 | 177.1s | 69 | 40ms | 643ms | 340ms steady-state* |
| **coreuse 1.0.0** | **10/10** | **68.0s** | **64** | **33.3ms** | **264.03ms** | 2535.8ms |
| agent-desktop 1.4.0 | 9/10 | **54.2s** | 64 | 245.0ms | 523.0ms | **1118.6ms** |

\* Aside's launch is bimodal: steady-state/already-running launches median 340ms,
but five first-launches-per-app in the recorded pass took **26.3–29.4s each** (server-internal
wait; immediate retries report "already running" in 18–47ms). Those five cliffs sum to
140.6s of aside's 177.1s total. Warm-up did not wash them out — the process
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
| Calculator | ✅ 5.7s | 12 | ✅ 6.6s | 9 | ✅ 6.3s | 5 |
| TextEdit | ✅ 29.4s | 8 | ✅ 11.9s | 9 | ✅ 9.1s | 10 |
| Finder | ✅ 2.3s | 4 | ✅ 2.0s | 5 | ✅ 1.8s | 7 |
| Safari | ✅ 33.3s | 7 | ✅ 9.5s | 7 | ✅ 6.7s | 6 |
| Terminal | ✅ 5.2s | 9 | ✅ 6.7s | 7 | ✅ 7.6s | 9 |
| Calendar | ✅ 31.5s | 6 | ✅ 6.2s | 5 | ✅ 6.2s | 6 |
| Clock | ✅ 31.7s | 6 | ✅ 6.1s | 5 | ✅ 5.5s | 5 |
| Dictionary | ✅ 32.1s | 7 | ✅ 6.9s | 6 | ✅ 5.5s | 6 |
| System Settings | ✅ 1.1s | 2 | ✅ 6.0s | 5 | ✅ 2.2s | 4 |
| Reminders | ❌ 4.9s | 8 | ✅ 6.1s | 6 | ❌ 3.5s | 6 |
| **Total** | **9/10 · 177.1s** | **69** | **10/10 · 68.0s** | **64** | **9/10 · 54.2s** | **64** |

Failures: aside Reminders (Today rejected covered/out-of-view, nothing pressed);
agent-desktop Reminders (`POLICY_DENIED` — Today node exposes only RightClick headless);
coreuse: none.

## Median latencies (recorded pass)

![Median latencies](benchmarks-assets/medians-3way.png)

| Operation median | aside | coreuse | agent-desktop |
|---|---|---|---|
| snapshot / state | 40ms | 33.3ms | 245.0ms |
| click | 643ms | 264.03ms | 523.0ms |
| launch (steady-state) | 340ms* | 2535.8ms | 1118.6ms |
| press_key | 11ms | 25.77ms | 188.2ms |
| set_value | 7ms | 0.54ms (n=1) | 103.3ms |
| type_text / type | 76ms | 43.28ms | 102.7ms |

\* Aside launch median excludes its bimodal first-launch cliffs (26–29s each, see headline).

## Micro-benchmarks (7 reps each, medians in ms)

| Micro | aside | coreuse | agent-desktop |
|---|---|---|---|
| snapshot Calculator (default) | 16 | 0.44 | 220.7 |
| click Calculator digit (by ref/match) | 292 | 1.57 | 441.3 |
| press Return frontmost Calculator | 55 | 43.47 | 215.2 |
| set_value TextEdit text area | 1 | 0.34 | 94.1 |
| type 20 chars TextEdit | 72 | 32.27 | 91.6 |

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
