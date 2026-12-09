# Benchmarks — coreuse vs agent-desktop (aside historical)

Generated from the committed result files by [`bench/make_benchmarks.py`](bench/make_benchmarks.py).
Primary evidence: the re-audit after coreuse's speed fixes ([`verify-v2/`](verify-v2/)) —
strictly sequential subagents, warm-up pass discarded, fresh restart, recorded pass,
7-rep micro-medians, every >5s call investigated. Earlier suites are retained as raw
evidence ([`verify-final/`](verify-final/), [`verify-20/`](verify-20/), [`bench/`](bench/))
but superseded below.

## Headline (re-audit v2, same 10 tasks for both servers)

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| **coreuse 1.0.0** | **10/10** | 69.5s | **64** | **58.17ms** | **241.59ms** | 2777.04ms |
| agent-desktop 1.4.0 | 9/10 | **46.9s** | **64** | 394.6ms | 265.8ms | **793.3ms** |

Coreuse is the only server passing everything (agent-desktop's Reminders Today click is
`POLICY_DENIED` headless) and wins the snapshot→act loop medians; agent-desktop wins total
wall and launch (its launches return at first window; coreuse cold launches under load
ran hotter in this run — see caveats). Full verdict: [`verify-v2/VERDICT_V2.md`](verify-v2/VERDICT_V2.md).

Historical aside (munim) proper-test totals, for context: 9/10 · 177.1s ·
69 calls — its total is dominated by five reproducible 26–29s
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
| Calculator | ✅ 7.5s | 9 | ✅ 4.7s | 5 |
| TextEdit | ✅ 12.1s | 9 | ✅ 8.9s | 10 |
| Finder | ✅ 2.2s | 5 | ✅ 1.4s | 7 |
| Safari | ✅ 10.8s | 7 | ✅ 5.3s | 6 |
| Terminal | ✅ 7.2s | 7 | ✅ 8.8s | 9 |
| Calendar | ✅ 6.5s | 5 | ✅ 5.0s | 6 |
| Clock | ✅ 6.7s | 5 | ✅ 4.4s | 5 |
| Dictionary | ✅ 7.2s | 6 | ✅ 4.9s | 6 |
| System Settings | ✅ 2.9s | 5 | ✅ 1.1s | 4 |
| Reminders | ✅ 6.3s | 6 | ❌ 2.4s | 6 |
| **Total** | **10/10 · 69.5s** | **64** | **9/10 · 46.9s** | **64** |

## Median latencies (recorded pass)

![Median latencies v2](benchmarks-assets/medians-v2.png)

| Operation median | coreuse | agent-desktop |
|---|---|---|
| snapshot / state | 58.17ms | 394.6ms |
| click | 241.59ms | 265.8ms |
| launch | 2777.04ms | 793.3ms |
| press | 53.7ms | 220.9ms |
| set_value | 7.04ms (low-n) | 102.2ms |
| type | 64.12ms (low-n) | 101.0ms (low-n) |

## Micro-benchmarks (7 reps each, medians in ms, excluded from walls)

| Micro | coreuse | agent-desktop |
|---|---|---|
| snapshot Calculator (default) | 0.47 | 243.7 |
| click Calculator digit (by ref/match) | 6.85 | 168.3 |
| press Return frontmost Calculator | 131.49 | 237.3 |
| set_value TextEdit text area | 0.86 | 93.5 |
| type 20 chars TextEdit | 32.87 | 99.0 |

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
