# VERDICT_FINAL — proper three-way computer-use test (aside vs coreuse vs agent-desktop)

Protocol: warm-up pass (unrecorded) + fresh server restart + recorded pass; micro-medians 7 reps; medians not means; >5s outlier investigation with one retry; strictly sequential subagents A=aside, B=coreuse, C=agent-desktop (opencode/muse-ember-1.1-free, variant max, via delegate_task). Trust nothing from prior benches for numbers — all numbers below are from this run's recorded passes, recomputed by orchestrator from the three JSONs / `tool_latencies`.

## Step 0 — Install verification (orchestrator, 2026-12-09)

| Server | Binary path | Version / identity | tools/list | Permissions |
|---|---|---|---|---|
| aside / munim | `/Users/srihari/.local/bin/munim-computer-use` (copied from `~/.local/bin/archive-20261209/munim-computer-use`, `chmod +x`; Mach-O universal x86_64+arm64) | serverInfo name=`mt-desktop` title=`Munim Computer Use` version=`0.17.0` | 41 tools (list_apps, get_app_state, click, type_text, press_key, launch_app, activate_app, set_value, hover, browser_* …) | stdio initialize ok |
| coreuse | `/Users/srihari/.local/bin/coreuse` (existing, Mach-O universal) | `coreuse 1.0.0` | 20 tools | check_permissions `accessibility:true, screen_recording:true` |
| agent-desktop | `/Users/srihari/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop` (`npm install -g agent-desktop`) | CLI version data `1.4.0` (aarch64 macos); MCP serverInfo `agent-desktop` `1.4.0` | 75 tools via `agent-desktop mcp` | `agent-desktop status`: accessibility `granted`, screen_recording `granted`, automation `unknown` |

No opencode.json edits (subprocess drivers only). Step 0 PASS for all three.

## Per-app recorded results (pass / wall_ms / calls)

| App | aside pass | aside wall | aside calls | coreuse pass | coreuse wall | coreuse calls | agent-desktop pass | agent-desktop wall | agent-desktop calls |
|---|---|---|---|---|---|---|---|---|---|
| Calculator | True | 5668 | 12 | True | 6587 | 9 | True | 6252 | 5 |
| TextEdit | True | 29417 | 8 | True | 11922 | 9 | True | 9053 | 10 |
| Finder | True | 2254 | 4 | True | 1962 | 5 | True | 1772 | 7 |
| Safari | True | 33317 | 7 | True | 9514 | 7 | True | 6669 | 6 |
| Terminal | True | 5224 | 9 | True | 6715 | 7 | True | 7635 | 9 |
| Calendar | True | 31490 | 6 | True | 6158 | 5 | True | 6230 | 6 |
| Clock | True | 31682 | 6 | True | 6125 | 5 | True | 5450 | 5 |
| Dictionary | True | 32123 | 7 | True | 6948 | 6 | True | 5498 | 6 |
| System Settings | True | 1099 | 2 | True | 5993 | 5 | True | 2190 | 4 |
| Reminders | False | 4873 | 8 | True | 6054 | 6 | False | 3472 | 6 |

- **aside totals:** pass 9/10, total_wall_ms 177147, total_calls 69
- **coreuse totals:** pass 10/10, total_wall_ms 67978.8, total_calls 64
- **agent-desktop totals:** pass 9/10, total_wall_ms 54221, total_calls 64

Failures (only): aside Reminders — Today candidates (`e5 Button "Today, 0 reminders, Selected"`, `e43 TextArea "Today "`) rejected as covered by AXMenuBar / out of view, nothing pressed. agent-desktop Reminders — direct Today `POLICY_DENIED`: "Target is not actionable: supported_action (direct semantic delivery is unavailable and physical fallback is denied)"; ancestor click `ACTION_FAILED`: "Selection was delivered but its effect could not be verified". coreuse: no failures.

## Recorded-pass medians (ms, recorded only)

| Server | snapshot | click | launch | press | set_value | type_text | n snapshot/click/launch |
|---|---|---|---|---|---|---|---|
| aside | 40 | 643 | 340 | 11 | 7 | 76 | 26/9/14 |
| coreuse | 33.3 | 264.03 | 2535.8 | 25.77 | 0.54 | 43.28 | 21/9/10 |
| agent-desktop | 245.0 | 523.0 | 1118.6 | 188.2 | 103.3 | 102.7 | 23/5/10 |

Caveats: coreuse recorded `set_value` n=1, type n=3; aside type n=1, hover n=1; agent-desktop type n=1 (Terminal used desktop_batch). coreuse recorded snapshots used `force_fresh=True` for read-back (its micro default path is cached, see below). agent-desktop snapshots: `timeout_ms:15000, interactive_only:true`. aside launch median (340 ms) is bimodal — see outliers.

## Micro-medians (7 reps each, excluded from per-app walls)

| Micro | aside median | coreuse median | agent-desktop median |
|---|---|---|---|
| (i) snapshot default Calculator | 16 | 0.44 | 220.7 |
| (ii) click Calculator digit by ref | 292 | 1.57 | 441.3 |
| (iii) press Return frontmost Calculator | 55 | 43.47 | 215.2 |
| (iv) set_value TextEdit text area | 1 | 0.34 | 94.1 |
| (v) type_text/type 20 chars TextEdit | 72 | 32.27 | 91.6 |

Micro notes: coreuse (i) 0.44 ms and (ii) 1.57 ms are its default/cached snapshot+click-by-match path (recorded force-fresh snapshot median is 33.3 ms / click 264 ms) — do not compare those two micro cells without that caveat. agent-desktop micro (iii) press: 6/7 ok (rep1 frontmost no-app press `POLICY_DENIED`, reps 2–7 app-targeted); (i) first rep 2346.3 ms, rest ~213–223 ms. Full min/max/reps in each JSON.

## Outlier report (every recorded call >5s, with retry classification)

### aside — 5 outlier(s)
- TextEdit / launch_app / 26301 ms — cause: cold launch / server-internal wait (evidence: first launch_app for app in recorded pass took 26301ms; immediate retry reported already running, retry_ms=41 retry_ok=True; was_first_launch_for_app=True) — retry: retry_ok=True retry_ms=41 retry_text='TextEdit is already running (pid 5402) — nothing was started. Read it with get_app_state app="5402", or bring it forward with activate_app'
- Safari / launch_app / 29354 ms — cause: cold launch / server-internal wait (evidence: first launch_app for app in recorded pass took 29354ms; immediate retry reported already running, retry_ms=47 retry_ok=True; was_first_launch_for_app=True) — retry: retry_ok=True retry_ms=47 retry_text='Safari is already running (pid 5542) — nothing was started. Read it with get_app_state app="5542", or bring it forward with activate_app'
- Calendar / launch_app / 28215 ms — cause: cold launch / server-internal wait (evidence: first launch_app for app in recorded pass took 28215ms; immediate retry reported already running, retry_ms=18 retry_ok=True; was_first_launch_for_app=True) — retry: retry_ok=True retry_ms=18 retry_text='Calendar is already running (pid 5697) — nothing was started. Read it with get_app_state app="5697", or bring it forward with activate_app'
- Clock / launch_app / 28380 ms — cause: cold launch / server-internal wait (evidence: first launch_app for app in recorded pass took 28380ms; immediate retry reported already running, retry_ms=34 retry_ok=True; was_first_launch_for_app=True) — retry: retry_ok=True retry_ms=34 retry_text='Clock is already running (pid 5830) — nothing was started. Read it with get_app_state app="5830", or bring it forward with activate_app'
- Dictionary / launch_app / 28334 ms — cause: cold launch / server-internal wait (evidence: first launch_app for app in recorded pass took 28334ms; immediate retry reported already running, retry_ms=33 retry_ok=True; was_first_launch_for_app=True) — retry: retry_ok=True retry_ms=33 retry_text='Dictionary is already running (pid 5913) — nothing was started. Read it with get_app_state app="5913", or bring it forward with activate_app'

### coreuse — 1 outlier(s)
- TextEdit / launch_app / 5691.37 ms — cause: cold launch (evidence: recorded ms=5691.37; first_for_app_tool=True; retry_ms=5688.85; retry_ok=True; loadavg_at_investigation=[13.21, 12.38, 13.63]; ) — retry: retry_ok=True retry_ms=5688.85 retry_text='{"pid": 7337, "name": "TextEdit", "running": true, "bundle_id": "com.apple.TextEdit", "is_active": false}' 

### agent-desktop — 0 outlier(s)
- none

**Unexplained outliers: 0 by the protocol definition** (every >5s call got an immediate retry and a classification). Plain caveat: aside's ~28s launches are classified cold-launch/server-internal-wait on the evidence "first launch for that app in recorded pass + retry already-running in 18–47 ms"; the internal mechanism of that wait was not directly observed inside the server. coreuse's sole outlier retry was also slow (5688.85 ms, ok) under loadavg ~13, consistent with cold launch/system load.

Aside launch outliers sum to 140584 ms of its 177147 ms total wall. Excluding them (hypothetical only, not the recorded result) aside recorded wall would be ~36563 ms.

## Ranking

**Overall for headless background agent-driven desktop work: 1) coreuse, 2) agent-desktop, 3) aside.**

- **coreuse wins:** only 10/10 pass; fast force-fresh snapshots (33.3 ms median) and clicks (264 ms); no launch cliff (launch median 2535.8 ms, max recorded launch ~5.7 s); background chords/cmd+q work in driver. Loses on: launch median is slowest of the three; recorded set_value/type samples small; micro snapshot/click numbers are cache-path and not comparable to force-fresh.

- **agent-desktop wins:** fastest total recorded wall (54,221 ms) despite 9/10; zero >5s outliers — tightest tail (launch range 684–1833 ms, snapshot max 2691 ms); clearest error/retry contract (`POLICY_DENIED`/`ACTION_FAILED` with disposition.retry); graceful `desktop_close_app` everywhere; batch clicks worked (Calculator 7+8). Loses on: snapshot median 245 ms (~7x coreuse/aside), click 523 ms, press 188 ms, set_value 103 ms — every round-trip is dearer; background modifier chords are policy-denied by design (TextEdit cmd+n, Terminal ctrl+c/type needed batch/fallbacks); Reminders Today not actionable headless.

- **aside wins:** when an app is already running it is the cheapest primitive engine — snapshot 40 ms, press 11 ms, set_value 7 ms, micro snapshot 16 ms / set_value 1 ms; launch median 340 ms for repeat/already-running launches. Loses decisively on: five first-launch-per-app ~26–29 s cliffs in the recorded pass (even after warm-up + restart) making its total wall 177,147 ms (3.3x agent-desktop, 2.6x coreuse); recorded click median 643 ms is slowest; Reminders Today rejected as covered/out-of-view.

Where each is the right tool: verify-heavy loops → coreuse (or aside once running); complex multi-step with strict policy/auditability and tolerance for ~0.2–0.5 s per call → agent-desktop; already-running app with many cheap press/set steps and no cold launches → aside.

## Comparison vs prior claims

- **Aside cold-cliff (~30 s launch numbers): CONFIRMED in magnitude, and warm-up did not wash it out.** This clean protocol still recorded first `launch_app` per app at 26301 / 29354 / 28215 / 28380 / 28334 ms for TextEdit/Safari/Calendar/Clock/Dictionary, each retrying as already-running in 18–47 ms. Prior benches conflated cold artifacts with steady state; here the cliff is shown to be a repeatable per-cold-app server-internal wait, not a one-off first-touch that warm-up eliminates. Its steady-state medians (snapshot 40 ms, press 11 ms) are nonetheless real and fast.

- **Agent-desktop snapshot cost (prior 2-way median 1830 ms): REFUTED at that magnitude under this protocol; directional claim confirmed.** With `interactive_only:true, timeout_ms:15000` the recorded median is 245 ms and micro median 220.7 ms (first micro rep 2346 ms) — roughly 7x cheaper than the prior median, but still ~7x coreuse (33.3 ms) / aside (40 ms). Prior total wall 115,632 ms vs now 54,221 ms likewise halves, partly driver mechanisms (interactive-only snapshots, desktop_batch for Calculator clicks and Terminal typing fallback) — walls are comparable as task outcomes, not as pure primitive benchmarks.

- **Coreuse snapshot (prior ~69 ms): CONFIRMED same order** — now 33.3 ms force-fresh recorded median, total wall 67,979 ms vs prior 84,945 ms, again 10/10.

- Companion note: agent-desktop launch was already noted faster than coreuse in the prior 2-way; confirmed here (1118.6 ms vs 2535.8 ms median).

## Files

- aside: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/aside-results.json ; driver /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/bench_aside_final.py (superseded run preserved in verify-final/superseded-run1/)
- coreuse: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/coreuse-results.json ; driver /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/bench_coreuse_final.py
- agent-desktop: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/agentdesktop-results.json ; driver /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/bench_agentdesktop_final.py (superseded rev1/rev2 in verify-final/superseded-run2/ and superseded-run3/)
- this verdict: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/VERDICT_FINAL.md

Method caveats: drivers differ where a server lacks a capability headless (e.g. agent-desktop batch/background-chord fallbacks, coreuse force_fresh read-backs, aside cmd+q quits); per-app walls are end-to-end task outcomes including those fallbacks. Micro cells are as labelled in each JSON, with the coreuse cache caveat above. No server binary was edited/rebuilt/tuned by any subagent; no clipboard/password/send/purchase actions; System Settings read-only.
