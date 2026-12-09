# Two-way re-audit V2 — coreuse vs agent-desktop (aside/munim dropped)

Warm protocol for both (subagents A then B, strictly sequential, one persistent
MCP subprocess per pass): unrecorded warm-up (10 tasks) → server restart →
recorded pass (per-call monotonic timing, every call counted, 45 s/call timeout
→ app fail + restart + continue) → micro (7 reps, medians, excluded from walls)
→ outlier rule (every recorded call >5 s retried once if safe + classified).
Test-only: no server edited/rebuilt; no clipboard/passwords/sends; System
Settings read-only. Drivers reused/adapted from `verify-final/` bench scripts
with fresh numbers.

- A driver: [/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/bench_coreuse_v2.py](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/bench_coreuse_v2.py)
- A results: [/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/coreuse-results.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/coreuse-results.json)
- B driver: [/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/bench_agentdesktop_v2.py](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/bench_agentdesktop_v2.py)
- B results: [/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/agentdesktop-results.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v2/agentdesktop-results.json)

## Install verification (orchestrator, STEP 0)

| Server | Binary | Version | Tools | Accessibility | Screen Recording | Other |
|---|---|---|---|---|---|---|
| coreuse | `/Users/srihari/.local/bin/coreuse` | serverInfo `coreuse 1.0.0` | **20** (`tools/list` enumerated) | `true` | `true` | Mach-O universal (x86_64+arm64), Dec 9 18:03 post-fix build |
| agent-desktop | `/Users/srihari/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop` | **1.4.0** (`--version` + `status`) | 75 per MCP handshake (B JSON) | granted | granted | automation also granted; no reinstall needed |
| aside/munim | `~/.local/bin/munim-computer-use` | — | — | — | — | **Absent** (`No such file or directory`), archived today; not tested, not installed, `opencode.json` untouched |

Both install checks passed; neither subagent reported a differing permission state.

## Scoreboard (recorded pass)

| Metric | coreuse | agent-desktop | Winner |
|---|---|---|---|
| Pass | **10/10** | 9/10 | coreuse |
| Total wall (ms) | 69,506.45 | **46,948** | agent-desktop |
| Total calls | 64 | 64 | tie |
| Median snapshot (ms) | **58.17** | 394.6 | coreuse (6.8×) |
| Median click (ms) | **241.59** | 265.8 | coreuse (by 24 ms — near-tie) |
| Median launch (ms) | 2,777.04 | **793.3** | agent-desktop (3.5×) |
| Median press (ms) | **53.7** | 220.9 | coreuse |
| Median set_value (ms) | **7.04** (n=1) | 102.2 (n=4) | coreuse (low-n, see caveats) |
| Median type (ms) | **64.12** (n=3) | 101.0 (n=1 recorded; Terminal typing via batch) | coreuse (low-n) |
| Median quit (ms) | 821.9 (n=1 failed close; real quits via `press_key cmd+q confirm:true` counted under press) | **317.9** (`desktop_close_app`) | agent-desktop (definitions differ, see caveats) |
| Outliers >5 s | 1 (0 unexplained) | 0 (0 unexplained) | agent-desktop |

### Per-app (pass / wall_ms / calls)

| App | coreuse | agent-desktop |
|---|---|---|
| Calculator | ✅ 7,513.26 / 9 | ✅ 4,728 / 5 |
| TextEdit | ✅ 12,132.3 / 9 | ✅ 8,932 / 10 |
| Finder | ✅ 2,203.41 / 5 | ✅ 1,413 / 7 |
| Safari | ✅ 10,754.84 / 7 | ✅ 5,343 / 6 |
| Terminal | ✅ 7,212.32 / 7 | ✅ 8,791 / 9 |
| Calendar | ✅ 6,546.16 / 5 | ✅ 4,977 / 6 |
| Clock | ✅ 6,663.7 / 5 | ✅ 4,420 / 5 |
| Dictionary | ✅ 7,241.63 / 6 | ✅ 4,886 / 6 |
| System Settings | ✅ 2,938.08 / 5 (read-only; quit refused by coreuse deny-list `SAFETY_DENIED_APP`, left alone) | ✅ 1,076 / 4 (read-only) |
| Reminders | ✅ 6,300.75 / 6 | ❌ 2,382 / 6 — Today click `POLICY_DENIED` (`supported_action`); ancestor cell click `ACTION_FAILED` "Selection was delivered but its effect could not be verified", disposition retry=unsafe, correctly not retried |

### Micro medians (7 reps, excluded from walls; ms)

| Op | coreuse | agent-desktop |
|---|---|---|
| snapshot (Calculator default) | 0.47 (min 0.39, max 3.29) — **default/cached path** | 243.7 (234.5–2,353.5) — fresh `interactive_only:true, timeout_ms:15000` |
| click digit by ref | 6.85 (3.06–16.51) | 168.3 (157.2–191.1) |
| press Return (frontmost Calculator) | 131.49 (51.83–216.8) | 237.3 (66.4–240.3; rep 1 frontmost press `POLICY_DENIED`, remainder app-targeted) |
| set_value (TextEdit area) | 0.86 (0.5–4.41) | 93.5 (91.2–95.7) |
| type 20 chars (TextEdit) | 32.87 (32.56–39.17) | 99.0 (92.3–105.4) |

Caveat: micro snapshot/click are **not like-for-like** — coreuse micro measures
its default (cache-allowed) snapshot path (its JSON notes recorded tasks use
`force_fresh=True` to bypass the 4 s cache, median 58.17 ms), while
agent-desktop micro takes a fresh interactive snapshot per rep. Use the
recorded-pass medians for cross-server claims; micro is valid within-server.

## Outlier report (>5 s recorded calls, retried once, classified)

- **coreuse: 1 total, 0 unexplained.** TextEdit `launch_app` 5,200.03 ms —
  classified **cold launch** (first-for-app/tool; retry 5,142.86 ms ok;
  loadavg at investigation [44.25, 32.59, 21.31] — machine heavily loaded
  during A). No 45 s timeouts hit.
- **agent-desktop: 0 total, 0 unexplained.** No call exceeded 5 s in the
  recorded pass.

High machine load during A is noted as a possible inflator of coreuse
launch/wall numbers; B's JSON does not record loadavg, so no matched-load
claim is made either way.

## Category-by-category winners

| Category | Winner | Margin / note |
|---|---|---|
| Pass | coreuse | 10/10 vs 9/10 (agent-desktop Reminders Today unverifiable) |
| Total wall | agent-desktop | 46,948 vs 69,506 ms (−32%) despite one app failing early |
| Calls | tie | 64 vs 64 |
| Snapshot | coreuse | 58.17 vs 394.6 ms recorded median |
| Click | coreuse (nominal) | 241.59 vs 265.8 ms — 24 ms gap, effectively a tie |
| Launch | agent-desktop | 793.3 vs 2,777.04 ms |
| Press | coreuse | 53.7 vs 220.9 ms |
| set_value | coreuse (low-n) | 7.04 ms n=1 vs 102.2 ms n=4 |
| type | coreuse (low-n) | 64.12 ms n=3 vs 101.0 ms n=1 recorded (+ batch route for Terminal) |
| Quit | agent-desktop (definition differs) | 317.9 ms `desktop_close_app` vs coreuse 821.9 ms single failed `close_window` (successful coreuse quits are `press_key cmd+q`, in press median) |

**Overall ranking for headless background agent work:**
1. **coreuse** — completes everything (10/10), cheapest snapshot→act loops
   (snapshot/press/click), background-friendly chords (`cmd+q confirm:true`,
   match targeting). Pays for it in launch latency and total wall.
2. **agent-desktop** — fastest launch-to-done and total wall, clean graceful
   `desktop_close_app`, but snapshot-heavy loops, one hard fail (Reminders),
   and design refusals that force workarounds: modifier chords to background
   apps refused (`process_focus` → button/menu refs, address-field
   `set_value`, `desktop_batch` CGEventPostToPid for Terminal with
   `_`→`shift+-` mapping; costs recorded per-workaround in B JSON), headless
   hover `POLICY_DENIED` (Finder, recorded unsupported per protocol).

If a workload is launch-many-short-tasks, agent-desktop's wall advantage
matters more; for snapshot-driven multi-step background work, coreuse's
pass completeness and loop medians win. That trade-off is stated plainly
rather than collapsed into one number.

## vs prior proper-test numbers — flipped or held?

Prior: coreuse launch 2,536 / snapshot 33.3 / click 264 ms;
agent-desktop launch 1,119 / snapshot 245 / click 523 ms.

| Category | Prior winner | V2 | Verdict |
|---|---|---|---|
| coreuse launch | (slower) 2,536 → **2,777.04** (+9.5%) | agent-desktop still wins launch | **Held** (coreuse slightly worse) |
| coreuse snapshot | 33.3 → **58.17** (+75%) | coreuse still wins snapshot by 6.8× | **Held** (both slower; coreuse snapshot degraded most in % terms) |
| coreuse click | 264 → **241.59** (−8.5%) | coreuse still nominally wins | **Held, but flipped from decisive to near-tie** (see below) |
| agent-desktop launch | 1,119 → **793.3** (−29%) | still wins launch | **Held, improved** |
| agent-desktop snapshot | 245 → **394.6** (+61%) | still loses snapshot | **Held** (worse) |
| agent-desktop click | 523 → **265.8** (−49%) | now within 24 ms of coreuse | **Effectively flipped**: from clear loss (2×) to statistical tie; nominal winner unchanged |

No outright winner changed hands. The material movement is agent-desktop
click (halved, erasing coreuse's click lead) and coreuse snapshot (+75%,
shrinking but not surrendering its snapshot lead). Total-wall leadership
(agent-desktop) is consistent with its launch advantage.

## Caveats (load-bearing)

1. **Low-n medians:** set_value/type/quit medians rest on n=1–4 recorded
   calls per server (see scoreboard); direction agrees with micro and
   mechanisms, but treat exact ms as indicative, not precise.
2. **Quit definition asymmetry:** coreuse quits via `press_key cmd+q` counted
   under press; its `quit` bucket is one failed `close_window`. agent-desktop
   quit is `desktop_close_app` (n=10 recorded entries incl. attempts).
3. **Micro snapshot asymmetry:** coreuse micro = default/cached (0.47 ms);
   agent-desktop micro = fresh interactive (243.7 ms). Recorded-pass
   snapshot medians (fresh read-back) are the comparable figures.
4. **Machine load:** coreuse run recorded loadavg ≈44/33/21 at outlier
   investigation; launches/walls for A may be load-inflated. B load not
   recorded — no matched-load launch claim beyond the recorded numbers.
5. **B transparency note:** B run 1 exposed a driver bug (bare `_` press
   `INVALID_ARGS`); preserved as `agentdesktop-results-run1-terminal-underscore-fail.json`,
   fixed with probe-verified `shift+-` mapping, full protocol re-run. The
   reported B numbers are the clean re-run.
6. agent-desktop start-of-pass `pkill Safari` hit `Operation not permitted`
   (noted in B quirks); Safari task still passed via launched instance.
