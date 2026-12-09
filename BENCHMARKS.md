# Benchmarks — coreuse vs aside vs agent-desktop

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
| 10-app wall | 142.9s (9/10, 74 calls) | **21.0s (10/10, 67 calls)** | — |
| 20-app independent wall | 417.7s (18/20, 243 calls) | **110.6s (17/20 nominal\*, 226 calls)** | — |
| 2-way wall | — | **84.9s (10/10, 64 calls)** | 115.6s (9/10, 64 calls) |

\* Coreuse's 20-app "fails" are a driver bug (Image Capture bundle-id) and a Notes
delete contaminated by aside's leftover note; the only clean failures (Notes delete,
Stickies close) hit **both** servers. See [`verify-20/VERDICT.md`](verify-20/VERDICT.md).

## 10-app suite (same harness for both servers)

![10-app wall times](benchmarks-assets/wall-10app.png)

| App | aside | calls | coreuse | calls |
|---|---|---|---|---|
| calc | ✅ 4.2s | 13 | ✅ 1.1s | 7 |
| textedit | ✅ 30.3s | 12 | ✅ 2.6s | 12 |
| finder | ✅ 1.2s | 3 | ✅ 75ms | 3 |
| safari | ✅ 34.7s | 10 | ✅ 4.2s | 7 |
| terminal | ❌ 1.7s | 7 | ✅ 2.4s | 10 |
| calendar | ✅ 2.7s | 6 | ✅ 2.2s | 6 |
| clock | ✅ 32.4s | 6 | ✅ 2.5s | 6 |
| dictionary | ✅ 32.5s | 9 | ✅ 3.1s | 8 |
| settings | ✅ 1.2s | 3 | ✅ 1.1s | 3 |
| reminders | ✅ 2.0s | 5 | ✅ 1.7s | 5 |
| **Total** | **9/10 · 142.9s** | **74** | **10/10 · 21.0s** | **67** |

## Independent 20-app verification

Two sequential subagents (aside first, coreuse second), own drivers, parent re-derived
every number from the JSONs. Full analysis: [`verify-20/VERDICT.md`](verify-20/VERDICT.md).

![20-app wall times](benchmarks-assets/wall-20app.png)

| App | aside | calls | coreuse | calls |
|---|---|---|---|---|
| Calculator | ✅ 6.5s | 17 | ✅ 3.4s | 12 |
| TextEdit | ✅ 30.4s | 14 | ✅ 4.8s | 14 |
| Finder | ✅ 1.9s | 5 | ✅ 915ms | 5 |
| Safari | ✅ 37.4s | 11 | ✅ 7.3s | 11 |
| Terminal | ✅ 4.7s | 13 | ✅ 3.5s | 13 |
| Calendar | ✅ 5.3s | 9 | ✅ 4.4s | 9 |
| Clock | ✅ 31.9s | 9 | ✅ 3.7s | 9 |
| Dictionary | ✅ 31.8s | 10 | ✅ 3.7s | 10 |
| System Settings | ✅ 2.2s | 6 | ✅ 2.0s | 6 |
| Reminders | ✅ 5.4s | 14 | ✅ 3.7s | 10 |
| Notes | ❌ 39.6s | 29 | ❌ 10.8s | 27 |
| Stickies | ❌ 34.6s | 27 | ❌ 5.9s | 27 |
| Weather | ✅ 30.9s | 9 | ✅ 5.9s | 9 |
| Stocks | ✅ 34.4s | 10 | ✅ 5.3s | 10 |
| Maps | ✅ 7.4s | 10 | ✅ 5.6s | 10 |
| Mail | ✅ 12.8s | 12 | ✅ 21.0s | 8 |
| Contacts | ✅ 33.5s | 13 | ✅ 6.7s | 8 |
| Preview | ✅ 30.5s | 7 | ✅ 4.6s | 9 |
| Font Book | ✅ 5.8s | 10 | ✅ 5.1s | 9 |
| Image Capture | ✅ 30.6s | 8 | ❌ 2.3s | 10 |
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
| state:calculator | 19.8 | 0.5 |
| state_cold:calculator | 128.6 | 35.5 |
| state:finder | 26.7 | 0.7 |
| state_cold:finder | 186.1 | 104.8 |
| state:Safari | 15.2 | 0.9 |
| state_cold:Safari | 45.7 | 0.5 |
| state:systempreferences | 26.0 | 0.6 |
| state_cold:systempreferences | 93.7 | 1.1 |
| state:TextEdit | 13.6 | 0.5 |
| state_cold:TextEdit | 63.9 | 0.9 |
| set_value(id) | 0.7 | 0.5 |
| click(id) | 298.4 | 2.1 |
| press_key | 51.6 | 5.4 |
| wait_overhead_ms | 5.3 | 5.2 |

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
