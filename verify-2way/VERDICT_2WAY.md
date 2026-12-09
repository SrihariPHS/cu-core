# Two-Way Computer-Use Verdict — coreuse vs agent-desktop

Date: 2026-12-09. Orchestrated strictly sequentially (A coreuse first, B agent-desktop
only after A's completion was delivered). Aside/munim was dropped from this test and
was not tested. Orchestrator did not drive apps; both runs were driven by their
subagents' own Python drivers over one persistent MCP stdio subprocess each.
Orchestrator independently re-computed pass/wall/calls and medians from the two
result JSONs (values below match the files exactly).

Artifacts:

- coreuse driver: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way/bench_coreuse.py
- coreuse results: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way/coreuse-results.json
- agent-desktop driver: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way/bench_agentdesktop.py
- agent-desktop results: /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way/agentdesktop-results.json

Servers: coreuse 1.0.0 (20 tools, `/Users/srihari/.local/bin/coreuse`) vs
agent-desktop 1.4.0 (75 tools listed, MCP 2024-11-05,
`/Users/srihari/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop`, spawned as
`agent-desktop mcp`, headless, never `--headed`). Both: 0 server restarts, 0
45-second per-call timeouts in the final runs. Both drivers were iterated by their
subagents before the final clean run; numbers here are the final runs only.

## Per-app table (pass / wall_ms / calls)

| App | coreuse pass | coreuse wall_ms | coreuse calls | agent-desktop pass | agent-desktop wall_ms | agent-desktop calls |
|---|---|---|---|---|---|---|
| Calculator | ✅ | 8874.31 | 9 | ✅ | 9209 | 5 |
| TextEdit | ✅ | 15699.01 | 9 | ✅ | 24099 | 10 |
| Finder | ✅ | 2115.67 | 5 | ✅ | 9241 | 7 |
| Safari | ✅ | 14068.45 | 7 | ✅ | 13899 | 6 |
| Terminal | ✅ | 7237.35 | 7 | ✅ | 14163 | 9 |
| Calendar | ✅ | 6541.99 | 5 | ✅ | 12559 | 6 |
| Clock | ✅ | 7436.48 | 5 | ✅ | 10794 | 5 |
| Dictionary | ✅ | 7834.92 | 6 | ✅ | 7765 | 6 |
| System Settings | ✅ | 7998.68 | 5 | ✅ | 7208 | 4 |
| Reminders | ✅ | 7138.44 | 6 | ❌ | 6695 | 6 |
| **Total** | **10/10** | **84945.3** | **64** | **9/10** | **115632** | **64** |

Call-count caveat: both total 64 `tools/call`s, but they are not like-for-like.
agent-desktop's Calculator click sequence was one `desktop_batch` call wrapping
4 clicks (and Terminal used a 19-press batch), so its tools/call count understates
internal actions; coreuse's 64 are discrete calls. Wall time is the fair comparator.

## Median latencies (recomputed from per-tool samples in the JSONs)

| Operation | coreuse median | n | agent-desktop median | n |
|---|---|---|---|---|
| Launch | `launch_app` 3374.3 ms | 10 | `desktop_launch` 2765.3 ms | 10 |
| Snapshot / state | `get_app_state` 69.47 ms | 21 | `desktop_snapshot` 1830.0 ms | 23 |
| Click | `click` 355.11 ms | 9 | `desktop_click` 789.0 ms | 5 |
| Press key | `press_key` 58.21 ms | 16 | `desktop_press` 271.3 ms | 4 |
| Set value | `set_value` 2.2 ms | 1 | `desktop_set_value` 163.3 ms | 4 |
| Type | `type_text` 137.44 ms | 3 | `desktop_type` 90.7 ms | 1 |
| Quit / close | `close_window` 701.16 ms | 1 | `desktop_close_app` 1039.7 ms | 10 |

Other agent-desktop medians: `desktop_batch` 4663.2 ms (n=2), `desktop_list_windows`
553.6 ms (n=4). Ranges matter: coreuse `get_app_state` max was 371.09 ms;
agent-desktop `desktop_snapshot` ranged 204.0–5886.8 ms (no 15 s snapshot timeouts
occurred). coreuse `press_key` had one 6330.86 ms outlier (the failed System
Settings `cmd+q`, see quirks) despite a 58.21 ms median.

## Explicit verdict

**Rank for headless, background, agent-driven desktop work: 1) coreuse, 2) agent-desktop.**

coreuse passes 10/10 in 84,945 ms vs agent-desktop 9/10 in 115,632 ms — coreuse is
30,687 ms (26.5%) faster overall (agent-desktop took 1.36x the wall) at the same
tools/call count. The deciding factors are snapshot cost and background keyboard
support, not launch speed (agent-desktop's launch median is actually faster).

### Where coreuse wins

- **Snapshot economics:** `get_app_state` median 69.47 ms vs `desktop_snapshot`
  1830.0 ms (26x). Consequences compound: an agent can snapshot-verify after every
  action almost for free, which is exactly the loop both drivers used. Finder is the
  starkest case: 2115.67 ms vs 9241 ms for essentially launch+snapshot+snapshot.
- **Background key chords — the single biggest capability gap:** coreuse
  `press_key` delivered `cmd+n` (TextEdit), `cmd+l`+Return (Safari), `ctrl+c`
  (Terminal) and `cmd+q,confirm:true` quits to background apps. agent-desktop's
  modifier chords to background apps fail by design (`process_focus` /
  `background_chord`, `ACTION_FAILED`, retry=safe); `launch {activate:true}` is
  `POLICY_DENIED` (focus_steal). Every such task on agent-desktop needed a
  workaround: TextEdit via the Open-picker "New Document" button instead of `cmd+n`
  (24,099 ms, its slowest app), Terminal via a 19-press `desktop_batch`
  (per-character CGEventPostToPid) after `desktop_type` was `POLICY_DENIED` and
  `desktop_set_value` `ACTION_NOT_SUPPORTED` on the shell.
- **Match targeting:** clicks by `match{query,role,index}` + `return_state:true`
  avoided ref bookkeeping entirely (Calculator 7/Add/8/Equals, Calendar Today,
  Clock World Clock, Reminders Today). No snapshot→parse-refs→click round trips,
  no stale refs. agent-desktop requires fresh snapshot refs (`@<snapshot>:eN`);
  its own probe hit `STALE_REF` on image-role and `desktop_find` refs.
- **Reminders Today click (the pass-count difference):** coreuse `click
  match{query:"Today",index=0},return_state:true` worked. agent-desktop's Today
  node advertises only `RightClick`: direct click `POLICY_DENIED`, ancestor-cell
  click `ACTION_FAILED` ("Selection was delivered but effect could not be verified")
  and probing confirmed selection does not change. FAIL is genuine, not a driver bug.
- **Hover in headless mode:** coreuse `hover` worked (2 samples, median 145.52 ms,
  Finder). agent-desktop `desktop_hover` exists but returns `POLICY_DENIED`
  (cursor_move, needs `--headed`) in headless mode.

### Where agent-desktop wins (or is better than it first looks)

- **Launch:** median 2765.3 ms vs coreuse 3374.3 ms (−609 ms, −18%), tighter range
  (1207–4555 ms vs 137–5982 ms).
- **Graceful quit:** `desktop_close_app` worked for every app it was used on
  (median 1039.7 ms), including System Settings (its joint-fastest app, 7208 ms,
  4 calls). coreuse's `cmd+q` did **not** quit System Settings; the driver fell
  back to `close_window(window_index=0)`. TextEdit quit on coreuse also hit a
  save dialog whose button is `Delete` (not "Don't Save") and which requires
  `confirm:true` (`SAFETY_CONFIRM_REQUIRED` otherwise); benign, but a coreuse-side
  quirk.
- **`set_value` fields:** median 163.3 ms (n=4); Safari address field and
  Dictionary search both done cleanly this way (Safari 13,899 ms actually beat
  coreuse's 14,068 ms). coreuse's `set_value` median (2.2 ms) is n=1 — too small
  to rank on.
- **Explicit safety/retry semantics:** errors carry `error.disposition.retry`
  (`safe`/`unsafe`) and policy codes (`POLICY_DENIED` with supported_action),
  which makes safe agent retry rules mechanical. `desktop_batch` is also a real
  asset for known click sequences (Calculator 4/4 in one 1793 ms server-side batch).
- **Snapshot timeouts / lease costs:** none observed. No 45 s timeouts, no
  restarts, no snapshot deadline failures on either server in the final runs, and
  no lease-style charges appear in either results file. agent-desktop's worst
  snapshot was 5886.8 ms against its 15000 ms timeout — slow, but never fatal here.

### Where both lose / shared quirks

- **Ambiguity:** coreuse needed `match.index=0` for Finder "Group" hover and
  Reminders "Today" (`MATCH_AMBIGUOUS` otherwise). agent-desktop needed
  `window_id`-scoped snapshots for Finder (`AMBIGUOUS_TARGET` with >1 window) and
  `desktop_list_windows` read-back.
- **Non-obvious read-back surfaces:** coreuse's default `get_app_state` is
  interactive-only, so Calculator's display (`AXStaticText` "15") only appears with
  `full:true, interactive_only:false, force_fresh:true` — the subagent's first
  driver version false-matched element id `e15`; caught and fixed before the final
  run. agent-desktop's interactive snapshot showed `7+8`/`15` statictexts directly.
- **Process cleanup:** at subagent start (and once for the orchestrator before B),
  `pkill Safari` hit "Operation not permitted" on one pid each time. Neither
  driver's results were affected; leftovers were still pkilled/verified.
- Launch behaviour differs in kind, not just speed: coreuse `launch_app` by
  `bundle_id` waits for the process but Calculator still needed `activate_app`
  (`is_active=false`); agent-desktop plain launch leaves apps in background
  (activate is policy-denied), so its driver polls snapshots on retry=safe
  `WINDOW_NOT_FOUND`/`APP_NOT_FOUND`.

### Which is easier for an agent, per task type

- **Click labelled buttons by name (Calculator, Calendar, Clock, Reminders):**
  coreuse — `match` + `return_state` is one call per click with read-back attached,
  no ref parsing. agent-desktop is workable (fresh snapshot, click/batch by ref)
  but Reminders shows a semantic-action gap coreuse doesn't have.
- **Keyboard-shortcut flows (new doc, address bar, ctrl+c, quit chord):** coreuse,
  decisively. On agent-desktop every modifier chord to a background app is refused
  by design, so the agent must hunt for menu/button equivalents or fall back to
  per-character press batches.
- **Fill a known text field (address/search):** tie, slight edge agent-desktop for
  the direct `set_value`-by-ref idiom when the field is in the snapshot; coreuse's
  usual path here (cmd+l + type) also worked, and its lone `set_value` was fast.
- **Terminal / shell typing:** coreuse — `type_text` + Return (+ ctrl+c) just works
  (7237 ms). agent-desktop needed a 19-press batch workaround (14163 ms).
- **Hover / pointer-only interactions:** coreuse in headless mode; agent-desktop's
  hover is headed-only by policy.
- **Multi-window disambiguation:** tie — both need an explicit disambiguator
  (`index` vs `window_id`).
- **Quit semantics:** agent-desktop — `desktop_close_app` graceful everywhere;
  coreuse usually `cmd+q,confirm:true`, but System Settings needed the
  `close_window` fallback and TextEdit's discard dialog needed the `Delete`+confirm path.
- **Verify-heavy loops (snapshot after every step):** coreuse, by 26x median
  snapshot cost. This is the main reason its total wall is lower despite slower launches.

### Bottom line

On this headless, background-operation test, coreuse is the faster, more complete,
and easier-to-drive-by-an-agent server: 10/10 vs 9/10, 84.9 s vs 115.6 s total wall,
69 ms vs 1830 ms median snapshot, 355 ms vs 789 ms median click. agent-desktop is
no toy — 9/10, faster launches, clean graceful quits, good `set_value`, and the
clearest error/retry contract of the two — but its snapshot cost and its by-design
refusal of background modifier chords and headless hover impose workaround tax on
exactly the tasks an autonomous agent performs most. If a future task demanded
focused/headed interaction or agent-desktop's broader 75-tool surface, this ranking
would need re-measurement; within what was tested, coreuse wins overall.
