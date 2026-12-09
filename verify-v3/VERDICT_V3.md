# Re-audit v3 verdict — coreuse (post-fix) vs agent-desktop ONLY

Date: 2026-12-09. Aside/munim was dropped from scope: not tested, not installed, `opencode.json` not edited.
Orchestration was strictly sequential: subagent A (coreuse) completed and delivered before subagent B
(agent-desktop) was launched; never two GUI-driving agents at once. Both subagents used the same warm
protocol: unrecorded warm-up (all 10 tasks) → server restart → recorded pass (per-call monotonic
timing, every call counted, 45 s/call timeout = app FAIL/restart/continue), micro excluded from
walls, outliers = every recorded call >5 s retried once and classified, medians only (never means),
loadavg sampled start/mid/end. Test-only: no server edited/rebuilt/tuned, no clipboard/passwords/sends,
System Settings read-only, agent-desktop never `--headed`, quits graceful (coreuse `cmd+q confirm:true`;
agent-desktop `desktop_close_app`, never `--force`).

Drivers/results:

- coreuse: [bench_coreuse_v3.py](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/bench_coreuse_v3.py), [coreuse-results.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/coreuse-results.json), [coreuse-run.log](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/coreuse-run.log)
- agent-desktop: [bench_agentdesktop_v3.py](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/bench_agentdesktop_v3.py), [agentdesktop-results.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/agentdesktop-results.json), [agentdesktop-run.log](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/agentdesktop-run.log)

## Install verification (STEP 0, re-confirmed by each subagent)

| Server | Path | Version | Tools / status | Permissions |
|---|---|---|---|---|
| coreuse | `/Users/srihari/.local/bin/coreuse` | serverInfo `1.0.0` ("coreuse 1.0.0 starting (stdio MCP, 20 tools)") | `tools/list` = **20** (check_permissions, list_apps, list_displays, launch_app, activate_app, get_app_state, click, right_click, hover, drag, scroll, set_value, select_text, type_text, press_key, close_window, screenshot, zoom, wait, run_steps) | `check_permissions`: **accessibility=true, screen_recording=true** (orchestrator check + subagent A warmup-first-call and recorded-start) |
| agent-desktop | `/Users/srihari/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop` → `../lib/node_modules/agent-desktop/bin/agent-desktop` | `agent-desktop 1.4.0` | `agent-desktop status` ok; no reinstall needed | accessibility **granted**, automation **granted**, screen_recording **granted** (orchestrator + subagent B) |
| aside/munim | `~/.local/bin/munim-computer-use` | — | **ABSENT** (`ls: No such file or directory`, checked at STEP 0 and again at verdict time) | not installed, not tested, per scope |

## Scoreboard (recorded pass)

| Category | coreuse | agent-desktop | Winner |
|---|---:|---:|---|
| Pass | 9/10 | 9/10 | **tie** (different apps fail) |
| Total wall | **49,431.07 ms** | 73,109 ms | **coreuse** (−32% vs AD) |
| Total calls | **64** | 67 | coreuse |
| Median snapshot | **33.97 ms** (get_app_state, n=20) | 550.9 ms (n=24) | **coreuse (~16×)** |
| Median click | **164.29 ms** (n=10) | 599.1 ms (n=7) | **coreuse (~3.6×)** |
| Median launch | **500.10 ms** (n=13) | 1,397.2 ms (n=10) | **coreuse (~2.8×)** |
| Median press | **106.89 ms** (n=14) | 196.4 ms (n=4) | coreuse |
| Median set_value | **32.62 ms** (n=1 — small-n caveat; micro confirms) | 120.6 ms (n=4) | coreuse |
| Median type | **45.62 ms** (n=3 — small-n caveat; micro confirms) | 112.2 ms (n=1 recorded `desktop_type`, a failed attempt; real Terminal typing went via `desktop_batch`) | coreuse |
| Median quit | no separate tool median — quits via `press_key cmd+q confirm:true`, counted inside press (106.89 ms) | 795.4 ms (`desktop_close_app`, n=10, incl. Finder INVALID_ARGS 79.5 ms) | coreuse (accounting differs: coreuse quit cost is inside press) |
| Hover | **376.18 ms, works** (match `Group` index=0, n=2) | 78.3 ms `POLICY_DENIED` headless (unsupported, recorded not failed) | coreuse (functional) |

### Per-app recorded (pass / wall_ms / calls)

| App | coreuse | agent-desktop |
|---|---|---|
| Calculator | ✅ 6,060.25 / 9 (7+8=15 verified; `activate_app` frontmost TIMEOUT noted, match clicks passed) | ✅ 6,682 / 5 (`desktop_batch` 4 ref clicks, server elapsed 1,398 ms; display 15 verified) |
| TextEdit | ✅ 9,480.37 / 9 (marker verified in fresh full snapshot; save dialog dismissed via exact `Delete` Button match) | ✅ 23,622 / 13 (marker verified; see outlier + chord workaround below) |
| Finder | ✅ 3,049.44 / 5 (windows 6, hover ok, snapshot again) | ✅ 2,475 / 7 (5 windows via list_windows + window_id-scoped snapshots; hover POLICY_DENIED; unscoped AMBIGUOUS_TARGET 227.5 ms) |
| Safari | ✅ 7,978.75 / 7 (cmd+l + type + Return; "Example Domain" read back) | ✅ 7,114 / 6 (address set_value + Return; Example verified) |
| Terminal | ✅ 5,300.40 / 7 (ctrl+c sent; echo marker typed+Return, marker visible) | ✅ 9,399 / 9 (ctrl+c/type/set_value refused → `desktop_batch` 27 char presses + Return, batch server elapsed 2,967 ms; marker executed, count ≥2) |
| Calendar | ✅ 4,220.75 / 5 (Today clicked) | ✅ 6,908 / 6 (Today clicked) |
| Clock | ✅ 4,236.68 / 5 (World Clock clicked) | ✅ 6,680 / 5 (World Clock radio clicked) |
| Dictionary | ✅ 5,135.16 / 6 (set_value apple; 62 occurrences read back) | ✅ 5,880 / 6 (set_value apple + Return; verified) |
| System Settings | ❌ 14.61 / 4 — launch denied by deny-list `SAFETY_DENIED_APP` (see transparency) | ✅ 1,336 / 4 (read-only, 1 window, 177 nodes) |
| Reminders | ✅ 3,954.66 / 7 (Today present, clicked) | ❌ 3,013 / 6 — exact chain in transparency below |

## Micro (7 reps each, median / min / max, ok-count; excluded from walls)

| Micro op | coreuse | agent-desktop |
|---|---|---|
| snapshot (Calculator) | 0.91 / 0.79 / 19.49, 7/7 | 211.0 / 199.1 / 2,309.4, 7/7 |
| click digit by ref | 4.85 / 3.27 / 38.30, 7/7 | 164.3 / 157.6 / 183.1, 7/7 |
| press Return frontmost Calculator | 25.02 / 12.78 / 110.25, 7/7 | 199.3 / 61.0 / 259.3, 6/7 (rep 1 no-app frontmost press `POLICY_DENIED`; rest app-targeted) |
| set_value TextEdit area | 32.42 / 32.28 / 42.13, 7/7 | 96.2 / 92.9 / 111.0, 7/7 |
| type 20 chars TextEdit | 35.10 / 33.97 / 84.47, 7/7 | 143.8 / 116.4 / 209.6, 7/7 |

Caveat (same as v2): micro snapshot/click forms are not like-for-like — coreuse micro measures its
default (cache-allowed) snapshot path and ref-click fast path, while agent-desktop micro takes a fresh
`interactive_only:true, timeout_ms:15000` snapshot per rep. Use recorded-pass medians above for
cross-server claims; micro is valid within-server and corroborates the set/type/press ordering.

## Outlier report (every recorded call >5,000 ms)

- **coreuse: 0 outliers, 0 unexplained.** Slowest recorded call 3,054.32 ms (`launch_app` TextEdit), counted in all stats, no drops, no retries needed. 0 server restarts in recorded pass (1 protocol restart warmup→recorded).
- **agent-desktop: 1 outlier, 1 unexplained (driver taxonomy), 0 dropped.** TextEdit `desktop_click` 5,083.5 ms on the 'New Document' button: server `TIMEOUT` / actionability_timeout, disposition `retry=safe`; immediate retry succeeded in 4,983.2 ms, and the app-level fresh-snapshot retry also succeeded. JSON classifier records `cause=other`; the evidence narrows it to a server-internal actionability preflight timeout (not cold launch, not a dialog, retry-safe) — but by the driver's own classification it stays counted as **1 unexplained**. Those two ~5 s clicks account for ~10 s of TextEdit's 23,622 ms wall. No other recorded call exceeded 5 s. 1 protocol restart (warmup→recorded), 0 failure restarts.

**Total unexplained across the audit: 1** (the agent-desktop one above, explicitly).

## Category winners and overall ranking

| Category | Winner (v3) |
|---|---|
| Pass | tie 9/10 – 9/10 (coreuse fails System Settings launch; agent-desktop fails Reminders click verification) |
| Total wall | **coreuse** 49,431 vs 73,109 ms |
| Calls | coreuse 64 vs 67 |
| Snapshot | **coreuse** 33.97 vs 550.9 ms |
| Click | **coreuse** 164.29 vs 599.1 ms |
| Launch | **coreuse** 500.10 vs 1,397.2 ms |
| Press | coreuse 106.89 vs 196.4 ms |
| set_value | coreuse 32.62 vs 120.6 ms (micro 32.42 vs 96.2 corroborates) |
| type | coreuse 45.62 vs 112.2 ms (micro 35.10 vs 143.8 corroborates; AD's real Terminal typing was via batch) |
| Quit | coreuse via `press_key cmd+q confirm:true` (inside press median) vs AD `desktop_close_app` 795.4 ms |

**Overall v3 ranking: 1) coreuse, 2) agent-desktop.** Coreuse is now ahead on every timed category
and on total wall, while pass completeness is tied (each server fails exactly one app the other passes).

## Vs re-audit v2 (coreuse launch 2,777 / snapshot 58 / click 242 / total 69.5 s; agent-desktop launch 793 / snapshot 395 / click 266 / total 46.9 s)

| Category | v2 | v3 | Verdict |
|---|---|---|---|
| Pass | coreuse 10/10 vs AD 9/10 (coreuse win) | 9/10 vs 9/10 | **Flipped to tie — coreuse regressed one app** (System Settings now denied at launch, see below); AD's Reminders failure is unchanged |
| Total wall | AD 46,948 vs coreuse 69,506 ms (AD win) | **coreuse 49,431 vs AD 73,109 ms** | **FLIPPED — coreuse now wins total wall** |
| Launch | AD 793.3 vs coreuse 2,777.04 ms (AD win, 3.5×) | **coreuse 500.10 vs AD 1,397.2 ms** | **FLIPPED decisively — coreuse launch −82% vs its v2 median; AD launch +76% vs its v2 median** (load confound below) |
| Snapshot | coreuse 58.17 vs AD 394.6 ms | coreuse 33.97 vs AD 550.9 ms | **Held, widened** (still ~16×) |
| Click | coreuse 241.59 vs AD 265.8 ms (24 ms near-tie) | coreuse 164.29 vs AD 599.1 ms | **Held, widened** from near-tie to ~3.6× (AD's v3 click median is pulled up by the TextEdit actionability timeouts) |
| Calls | tie 64 / 64 | coreuse 64 vs AD 67 | coreuse nominal |

Plainly: **launch and total wall both flipped** from agent-desktop (v2) to coreuse (v3). That is the
headline change of the post-fix build (poll-based launch, async warm cache): coreuse launch median fell
2,777 → 500 ms and its total wall fell 69.5 s → 49.4 s despite running under heavier machine load,
while agent-desktop's recorded launch median rose 793 → 1,397 ms and its wall rose 46.9 s → 73.1 s.
Snapshot and click leadership held for coreuse and widened. The one regression is pass completeness:
coreuse lost its perfect 10/10 because the post-fix build now refuses to *launch* the deny-listed
System Settings app.

### Load context (measurement quality)

Load was heavy and unrelated (headless-Chrome fps helpers at ~100% CPU × several, untouched):
coreuse start [15.41, 18.04, 17.05], mid [25.81, 21.79, 18.68], end [25.58, 21.93, 18.79];
agent-desktop start [18.82, 24.33, 21.20], mid [26.74, 25.35, 21.81], end [29.60, 25.52, 22.22].
Both runs were back-to-back under load (AD's start load was already higher), so v2→v3 absolute deltas
are load-confounded; the within-v3 back-to-back gaps (launch 500 vs 1,397 ms; wall 49.4 vs 73.1 s) are
the trustworthy comparison, and they are large.

## Transparency: failures, probes, workarounds, re-run disclosure

- **coreuse System Settings FAIL (recorded, counts):** `Refusing to launch denied app 'com.apple.systempreferences' (deny-list). Pass allow_denied_app=true to override (audited).` (`SAFETY_DENIED_APP`, all launch forms). Supplemental *unrecorded, excluded* probe (no re-run-to-pass): System Settings was already running; direct `get_app_state` without launch succeeded (263 ms, 2 windows) and `launch_app allow_denied_app=true` succeeded (41 ms) — [systemsettings-probe.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/systemsettings-probe.json). Conclusion: post-fix coreuse denies *launch* of the deny-listed app (v2 launched it without override); read-only observation of an already-running instance still works. Recorded result stands as FAIL.
- **agent-desktop Reminders FAIL (recorded, counts, identical to v2):** direct Today click `POLICY_DENIED` "Target is not actionable: supported_action (direct semantic delivery is unavailable and physical fallback is denied)" (91.4 ms); fallback nearest-clickable-ancestor (Today row cell) click `ACTION_FAILED` "Selection was delivered but its effect could not be verified" (430.0 ms, `delivered_unverified`, retry=unsafe, correctly not retried). Verify snapshot shows Today present/Selected, but no click returned ok, so FAIL stands.
- **agent-desktop re-run disclosure:** attempt 1 scored 8/10 (77,912 ms, 64 calls) because an unscoped System Settings snapshot returned `AMBIGUOUS_TARGET` with 2 pre-existing windows. Subagent B patched its driver with the same Finder-style `window_id`-scoped fallback (failed unscoped call still recorded), preserved attempt 1 at [agentdesktop-results-attempt1-8of10.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/agentdesktop-results-attempt1-8of10.json), and re-ran the *entire* protocol fresh. In the re-run's recorded pass System Settings had 1 window and the unscoped snapshot succeeded directly. All v3 agent-desktop numbers above are solely from the fresh re-run; no recorded call was cherry-picked.
- **agent-desktop chord refusals (by design, `process_focus`):** TextEdit `cmd+n` → `ACTION_FAILED` (199.6 ms) → 'New Document' button route (outlier above); Terminal `ctrl+c` → `ACTION_FAILED` (193.2 ms), shell `desktop_type` → `POLICY_DENIED`, `desktop_set_value` → `ACTION_NOT_SUPPORTED` → `desktop_batch` per-char presses + Return (server elapsed 2,967 ms, `_` mapped to `shift+-`); Safari `cmd+l` avoided via address-field set_value + non-modifier Return. Hover headless → `POLICY_DENIED` ("hover moves the pointer…", 78.3 ms) recorded unsupported. Finder `close_app` → `INVALID_ARGS` (protected process, expected).
- **coreuse notes:** match targeting + `return_state` used where supported; Calculator `activate_app` frontmost TIMEOUT recorded but task passed via match clicks (7+8=15 verified); all quits via `press_key cmd+q confirm=true` (TextEdit dialog dismissed via exact `Delete` match).
- **Cleanup:** both subagents verified server subprocesses terminated, no orphan bench processes, bench apps closed gracefully (Finder/System Settings left running as protected/already-running system apps per protocol).

## Bottom line

Post-fix coreuse flips the two categories agent-desktop owned in v2 — launch (500 ms vs 2,777 ms in v2,
now beating AD's 1,397 ms) and total wall (49.4 s vs 73.1 s) — while holding and widening its snapshot
(34 vs 551 ms) and click (164 vs 599 ms) leads. Pass is tied 9/10–9/10 for opposite reasons: coreuse's
new deny-list launch guard costs it System Settings, agent-desktop still cannot verifiably click
Reminders' Today. **Overall: coreuse #1, agent-desktop #2 in v3** (reverse of v2's wall/launch order).
