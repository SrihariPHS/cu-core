# PARITY_GAPS — munim vs coreuse: where an agent pays more calls / more wall-time

Read-only parity analysis for benchmarking `coreuse` against the incumbent
`munim-computer-use`. No GUI app or MCP computer-use tool was driven for this
report; every cost claim traces to the sources below.

| Surface | Source |
|---|---|
| munim tool catalog (41 tools, verbatim signatures) | [munim-tools.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/munim/munim-tools.json), [REVERSE_MUNIM.md](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/munim/REVERSE_MUNIM.md) |
| browse/browser lessons (§6–9) | [REVERSE_BROWSE.md](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/browse/REVERSE_BROWSE.md) |
| coreuse as-built (19 tools) | [README.md](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/README.md), [Tools.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift), [Actions.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift), plus [AXClient.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/AXClient.swift), [Models.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Models.swift), [KeyCodes.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/KeyCodes.swift), [AppLifecycle.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/AppLifecycle.swift) |

Cost accounting: **calls** = agent-visible MCP tool calls in the canonical
find → act → verify loop. **Time** = documented/code-visible sleeps and polls
only (munim `return_state` ≤2 s settle; coreuse `activate` polls of 150/250 ms
in [Actions.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift) / [Tools.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift);
12 ms per posted event in [EventPoster.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/EventPoster.swift)).
Where a range is given it is an agent-loop estimate from those mechanics, not a
measurement — the main agent's live benchmark owns measured timings.

Fairness note up front — coreuse already matches or beats munim on several axes,
and the fixes below must not regress them: `run_steps` accepts both `args` and
`arguments`, ≤50 steps (munim 20), `stop_on_error` option; `set_value` internal
fallback is 1 call where munim needs click+`type_text` (2 extra); per-`session_id`
snapshot isolation (munim desktop has none); `snapshot_id`/`generation` echoed on
results (browse lesson adopted); `truncated`/`dropped_queued` honesty counters;
`check_permissions` tool (munim has none); secure-value redaction in snapshots.

---

## 1. Canonical loops, costed

| Loop | munim | coreuse today | Delta driver |
|---|---|---|---|
| **A. Find "Save" → click → verify** (target inside first 1,000 walked elements) | 2 calls: `get_app_state{query}` (searches *past* `max_elements`; cap becomes max *matches*) → `click{element_id, return_state:true, state_query}` | 2 calls **if lucky**: `get_app_state` → `click{return_state}`. If target sits past the 1,000-element walk budget: +1 re-snapshot at `max_elements:5000` (huge JSON) = 3. If UI reacts asynchronously: returned state is pre-reaction, so +`wait` +`get_app_state` = 4 | G2 query cap, G3 no settle |
| **B. Launch app → snapshot → press button → verify** | 3 calls: `launch_app` (unique prefix, waits first window, background) → `get_app_state` → `click{return_state}` | 3 calls when the name resolves at top level of `/Applications` etc. (§G8 subfolder failure adds exploration calls). No launch→snapshot fusion either way | G8 |
| **C. Hover toolbar → click revealed menu item** | 3 calls: snapshot → `hover{return_state:true}` (state appended) → `click{return_state:true}` | 4 calls: snapshot → `hover` → **extra `get_app_state`** → `click`. `return_state` is not implemented on `hover` at all | G3 |
| **D. Copy/paste or undo shortcut in the app being driven** (`cmd+c`, `cmd+v`, `cmd+x`, `cmd+z`, `cmd+b`, `cmd+n`, `cmd+m`) | 1 call: `press_key{key:"c", modifiers:["cmd"]}` to the *working* app | **Fails**: `INVALID_PARAMS`. The letter table in [KeyCodes.swift:6](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/KeyCodes.swift:6) lacks `b c m n v x z`, so every one of these chords is unparseable. Agent must detour via click + select + `type_text`/`set_value` (+2–3 calls, focus-stealing) or give up. Separately, even parseable keys go to the *frontmost* app, not the working app, unless the agent repeats `app`/`pid` on every call | G4, G5 |
| **E. Fill a field that rejects AX value-set** | 3 calls: `set_value` (result honestly reports rejection) → `click` → `type_text`, all background | 1 call (`set_value` internal fallback: focus + activate + Cmd+A + type) **but** it activates/steals focus, skips verification, and reports `set:true` even if the typed text landed nowhere useful. Verifying responsibly = +1 snapshot = 2; discovering a silent failure in recovery = +2–3 more | G6 |
| **F. Web form in Chrome** (munim extension path vs coreuse desktop-AX path) | ~4 calls, background tab, user untouched: `browser_open_tab` → `browser_snapshot` → `browser_fill{return_state, wait_for_selector}` (verified value) → `browser_click{return_state}` | ~6–9 calls + focus theft: `launch_app` Chrome (+`activate_app` to be safe, since coreuse defaults target frontmost) → `get_app_state` on a ≫1,000-node web AX tree (query still capped, G2) → per-field click/`set_value`/`type_text` (each `type_text` activates Chrome to front). `browser_*` surface simply does not exist in coreuse v1 | G9 |

---

## 2. Gap table

| # | Loop step | munim cost | coreuse cost | Proposed fix (exact design) |
|---|---|---|---|---|
| G1 | **Find element before every act** — no match/selector targeting anywhere | Desktop: also id-only (parity). Browser/browse: `browser_*` by snapshot index + `wait_for_selector`; browse `ref` **or exactly-one selector** or coords ([REVERSE_BROWSE.md §5](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/browse/REVERSE_BROWSE.md): "ref-first, selector fallback, coords last") | Snapshot (1) + act (1) minimum, every time, even when the agent already knows the exact label | Add `match` hint to all element actions (§3.1): `click{match:{query:"Save", role?:"AXButton", index?:0}}`. Server resolves against the live tree *inside the act call*, stamps the fingerprint, acts via the existing checked lookup. **Saves 1 snapshot call per find→act loop — the single biggest call reduction available.** 0 matches → `TARGET_NOT_FOUND` with near-matches; >1 without `index` → `TARGET_AMBIGUOUS` listing ≤10 candidates (id/title/role/frame) so the retry needs no snapshot either |
| G2 | **`get_app_state{query}` on large trees** | Query searches the *whole* outline past `max_elements`; with a query, `max_elements` (default 800) caps *matches*; result says when the read stopped early | Walk budget (default 1,000, [Tools.swift:225](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:225)) is consumed **before** filtering: `snapshotObject` walks, *then* filters by query/interactive ([Tools.swift:234](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:234)). A target beyond element #1,000 in BFS order is invisible to the query → agent re-snapshots at 5,000 (max) with a giant payload, or misses it | Query-first walk (§3.3): when `query` is present, walk to a safety ceiling (e.g. 20,000 visited), collect matches + ancestors, stop after `max_elements` **matches** (default 800, munim semantics), return `truncated`/`visited_count` honestly. Also fix defaults: `max_depth` 14→18 (munim), display-default prune of layout/zero-frame/offscreen records (`offscreen:false` default, stored-but-hidden so ids still act), dialog/sheet scoping with `scope:"dialog"\|"window"\|"all"` |
| G3 | **`return_state` verify-after-act** | `return_state:true` on **every** action tool (click, right_click, hover, drag, scroll, type_text, press_key, set_value, select_text, run_steps): waits ≤2 s for the app to react, appends fresh state filtered by `state_query` | (a) **No settle at all**: `appendReturnState` ([Tools.swift:282](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:282)) snapshots instantly — for async UI the returned state is the *pre-change* tree, and its ids replace the store, so the agent burns `wait`+snapshot (+2) or acts on dead ids and retries. (b) **Missing on `hover`, `scroll`, `select_text`** — handlers never call `appendReturnState` ([Actions.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift) `handleHover`/`handleScroll`/`handleSelectText`) → +1 snapshot per such loop. (c) `state_query` works in the handler but is undiscoverable in several schemas; `run_steps` schema omits `return_state`/`state_query` though the handler honours them ([Tools.swift:410](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:410)) | Unified verify contract on **all** action tools (§3.2): `return_state`, `state_query`, `settle_ms` (default 2000, max 5000), `wait_for_query` + `wait_timeout_ms`. Poll internal snapshots every ~100 ms until the query matches or two consecutive tree fingerprints agree (min dwell ~150 ms), cap at settle budget; return `settle:{met, waited_ms, timed_out}` as **data, never a bare throw** (browse B wait-as-data, [REVERSE_BROWSE.md §8.4](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/browse/REVERSE_BROWSE.md)). Only the final snapshot's ids survive. Idle UIs exit after ~1–2 polls, so typical added latency is ~100–300 ms, not 2 s — and it *replaces* blind `wait`+snapshot pairs |
| G4 | **`press_key` targeting** — keys go to the wrong app by default | Key goes to "the app you are working in (the one you last clicked or focused)"; `activate_app` only when nothing has targeted an app yet | No `pid`/`app` ⇒ `AppLifecycle.frontmostPid()` ([Actions.swift:365](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift:365); same pattern in `type_text` :315, `scroll` :171–175, coord `hover` :113, coord `click` :82). In a background-app loop the keystroke lands in the **user's** frontmost app. Safe agents must repeat `app`/`pid` on every call (tokens) or `activate_app` first (+1 call, focus theft) | Default target resolution everywhere (§3.4): explicit `pid`/`app` > **`session.lastPid`** (already tracked, [Models.swift:112](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Models.swift:112)) > frontmost. `scroll` with no element targets `lastPid` instead of screen-centre-of-main-display. Result already echoes `pid` — keep, add `target_source:"explicit"\|"session"\|"frontmost"` so benchmark logs can prove it |
| G5 | **`press_key` vocabulary** | Single char via current layout; named incl. `insert`, `f1`–`f20`, punctuation names, `numpad*`; `modifiers:[cmd,shift,alt,ctrl,fn]` array advertised in schema | (a) **Missing letters `b c m n v x z`** ([KeyCodes.swift:6](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/KeyCodes.swift:6)) — `cmd+c/v/x/z/b/n/m` all `INVALID_PARAMS`. (b) `f13`–`f20`, `insert` absent. (c) Uppercase/shifted chars: parser lowercases, so `"A"` silently presses `a` **without Shift** (wrong key, wasted call + verify); `"!"`, `"@"` etc. unparseable. (d) `ArrowDown`-style names (browse vocabulary agents transfer) unparseable. (e) `modifiers` array *works* in the handler ([Actions.swift:339](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift:339)) but is absent from the schema. (f) One chord per call (munim parity; browse `press` takes a list + `count`) | Complete the table (§3.5): add `b:11 c:8 m:46 n:45 v:9 x:7 z:6`, `f13`–`f20`, `insert`, `arrowup/down/left/right` aliases; shifted-char handling (uppercase ⇒ add `.maskShift`; `!@#$%^&*()_+{}|:"<>?~` ⇒ base vk + Shift); advertise `modifiers` in schema; add `keys?:string[]` sequence + `count?:int` (1–50) and optional `element_id`/`match` to focus first — `press_key{keys:["tab","tab","return"]}` = 1 call instead of 3 |
| G6 | **`set_value` rejection fallback + `type_text` focus behaviour** | `set_value` is AX-only; on rejection the result *says so* and the agent falls back click+`type_text` — 3 calls but honest, background, no focus theft. `type_text` never calls `activate_app` ("do not call activate_app first") | Internal fallback (focus + `activate(pid,150ms)` + Cmd+A + unicode events, [Actions.swift:226](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift:226)) saves calls but: steals focus on every fallback, no readback verification (`set:true` regardless of outcome), and non-string failures dead-end in `ACTION_UNSUPPORTED` with no fallback hint. `handleTypeText` **unconditionally activates** its target pid ([Actions.swift:318](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift:318)) — up to 150 ms poll per call plus focus theft, every call. `select_text` select-all fallback likewise activates (:277) and silently widens a failed partial range to select-all (agent must verify: +1) | Keep the 1-call fallback, make it honest and background-first (§3.4): try AX → try AX-focus + Cmd+A + events **to pid without activating** → read back `AXValue` and return `{via, verified:bool, value_chars}`; `activate:true` opt-in param (advertised) for apps that truly need front; on verify failure return `ACTION_UNVERIFIED` with hint instead of false `set:true`. `type_text`: drop unconditional activate (`activate?:bool default false`); `select_text`: AX range incl. select-all via `AXSelectedTextRange(0,len)` before any Cmd+A path, return actual selected range |
| G7 | **Stale-id safety strength** (wrong-target acts cost recovery loops) | `Fingerprint` = role/label/value/geometry compared at action time; gone/changed ⇒ fail, nothing pressed | Fingerprint-**lite**: live *role only* ([Models.swift:131](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Models.swift:131)). After a re-snapshot, `e12` may be a *different* button — role matches, coreuse clicks it, agent discovers via verify and pays recovery calls; in the worst case the wrong button is destructive-confirm-gated only by title regex | Strengthen without breaking the model (§3.6): store `{role,title,desc,identifier,frame}` in `ElementMeta`; `lookup` fails `ELEMENT_STALE{changed_field}` on title/desc mismatch or frame-centre drift beyond tolerance. Re-stamp meta after a successful `set_value`/`type_text` on that element so legitimate sequential edits to the *same* field don't false-stale (browse: refs stable while the element persists) |
| G8 | **`launch_app` cold start** | `app` name (unique prefix ok) or bundle id; waits for first window; already-running ⇒ no-op + pid; background open; `wait_seconds:0` = fire-and-return. Reply: name + pid (agent still snapshots next: +1) | Schema requires **nothing** (all of `app/bundle_id/name/path` optional, [Tools.swift:40](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:40)); `activate` honoured in handler but unadvertised. Name lookup checks only *top-level* `*.app` in 3 dirs + prefix scan of the same ([AppLifecycle.swift:143](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/AppLifecycle.swift:143)) — apps nested in subfolders (e.g. Utilities) fail → exploration calls. Already-running returns `.first` instance silently (multi-instance ambiguity munim surfaces via `list_apps` titles/pids). `wait_seconds:0` still blocks on the open-completion semaphore (up to ~6 s timeout path) | (§3.7): recursive `*.app` stem-prefix search (depth ≥2 incl. `Utilities`); require exactly one of `app/bundle_id/name/path` in schema; advertise `activate`; multi-instance already-running returns `instances:[{pid,main_window_title}]` preferring the window-owning one; `wait_seconds:0` truly fire-and-forget (no semaphore wait); add **`return_state:true` → first-window snapshot appended** — cold-start loop drops from 2 calls to 1 |
| G9 | **No `browser_*` surface** (21 munim tools; browse §9 proposed surface) | Background signed-in Chrome tabs: open→snapshot→fill/click with `return_state`+`wait_for_selector`+verified values, global indices stable across snapshot pages, dialog scoping; user tab never touched | Coreuse v1 deliberately omits `browser_*` (README "v2 roadmap"); driving Chrome *windows* via desktop AX inherits G2 (huge trees), G4 (frontmost-default hazard — munim explicitly warns desktop tools on Chrome tabs hit the user's window), and event-path clicks with no hit-test (G10). This is munim's documented *fallback* mode, not its extension path | Interim (desktop-only, ships sooner): G1+G2+G4+G10 fixes make Chrome-window loops survivable. Proper fix is the already-synthesised v2 surface ([REVERSE_BROWSE.md §9](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/browse/REVERSE_BROWSE.md)): `browser_tabs_open{url,session_id}` (background), `browser_snapshot{offset,limit,query,wait_for_selector}` with **page-stable global indices**, actions sharing `return_state`/`wait_for_selector`/`wait_timeout_ms`, `browser_fill` with verified readback. Costed in loop F above: ~4 calls vs ~6–9 |
| G10 | **`click` event fallback: no scroll-into-view, no hit-test, toggle readback partial** | AXPress works scrolled-out; position clicks are hit-test-verified, scrolled into view, and **fail naming the cover** without pressing; checkbox/radio unchanged ⇒ error on *both* paths | AXPress only when left-button, count 1, and snapshot-time `actions` contains `AXPress` ([Actions.swift:54](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Actions.swift:54)); double-click and no-press elements go straight to centre-point events — offscreen centre clicks miss (agent: scroll + snapshot + re-click = +2), covered centre clicks hit the *cover* silently. `TOGGLE_UNCHANGED` checked only on the AXPress path, not the events path (:58 vs :70) | Server-side pre-flight in the events path (§3.8): `AXScrollToVisible` when offered + re-read live frame; hit-test centre against the target app and fail `TARGET_COVERED{covering}` pressing nothing (munim/browse semantics); toggle before/after readback on **both** paths, returned in the result (`toggle_before/after`) so verification needs no extra snapshot. Advertise `click_count` in schema (handler already reads it; schema shows only `double`) |
| G11 | **`list_apps` completeness** | Always: bundle id, pid, window count, frontmost; same-name instances show main-window title so the agent picks the window-owning pid in 1 call | `window_count`/`main_window_title` only when ≤40 regular apps ([AppLifecycle.swift:40](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/AppLifecycle.swift:40)). On a busy Mac the disambiguation data vanishes → guessed pid → failed/wrong snapshot (+1–2 calls). `include_background:false` default also hides accessory apps silently | Always compute `window_count` (one AX windows read per app — same call already made when ≤40); at minimum include it + title for **duplicate names** regardless of total count. Keep frontmost-first sort (a coreuse win) |
| G12 | **`screenshot`/`zoom` coordinate mapping + defaults** | Result text always states screen origin + pixels-per-point for pixel→point conversion; `max_width` default 1400; `quality` default 55 advertised | Mapping note added **only for display captures** ([Tools.swift:322](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:322)); window captures return `{target, window_id, title}` + pixel size ([Screenshotter.swift:123](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Screenshotter.swift:123)) — no window frame/scale; `zoom` meta lacks scale/downscale factor. Agent must detour via `list_displays`/`get_app_state` (+1–2 calls) before any image-grounded coordinate click. Default cap 1920px (vs munim 1400 max_width) also inflates image tokens/time per capture; `quality`/`max_width` honoured but unadvertised in schema | One mapping contract for every target (§3.9): always `mapping_note` + origin (points) + `pixels_per_point` (window: `imgW/frameW`; zoom: include rect + `scale`). Default longest side 1400 (keep `max_dimension` alias); advertise `quality`. Optional later: browse-style `labels:true` grounding |
| G13 | **`run_steps` mid-run invalidation + no conditional steps** | ≤20 steps; `return_state` on the run (prose) — ids valid until a step re-reads; stop-on-first-failure; per-step outcomes | Coreuse is better on cap (50), `args`/`arguments`, `stop_on_error` — but: schema hides `return_state`/`state_query` (handler supports, [Tools.swift:410](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:410)); a *step* carrying `return_state:true` silently re-snapshots mid-run and kills every later step's ids (retry-per-step unless the agent splits calls); screenshot steps drop the image entirely (`image_omitted_in_run_steps`, [Tools.swift:392](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:392)); no way to say "then wait until X appears" inside a run → agent breaks runs into snapshot-polling calls | (§3.10): advertise run-level verify params; **reject per-step `return_state` with hint** ("put `return_state` on `run_steps`", munim prose — resolves munim's own doc contradiction in the safe direction); add per-step `expect_query`/`expect_timeout_ms` (server polls internally, result carries `{met, waited_ms, observed}`, timeout = step failure with observed state attached); screenshot step returns `image_path` temp file + meta (or honours `include_images:true`) instead of dropping pixels silently |
| G14 | **`wait` is blind-only** | Desktop: same `wait{seconds}` (parity) — but munim *browser* actions carry `wait_for_selector`+timeout, and `return_state` settle absorbs most desktop waiting | `wait{seconds\|ms}` sleeps, full stop ([Tools.swift:356](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Tools.swift:356)). Conditional waits cost a polling loop: `wait`+snapshot ×N = 2N calls | Extend `wait` (§3.2): `wait{app/pid, until_query?, timeout_ms?, seconds?}` — polls snapshots server-side, returns `{met, waited_ms, observed_count}` as data on timeout (browse B). `get_app_state` gains the same `wait_for_query`/`wait_timeout_ms` pair (munim `browser_snapshot` parity, AX-query flavour). Absorbs most of G3's polling cost even where agents snapshot explicitly |
| G15 | **Snapshot payload size / tokens per loop** | Compact indented outline, interactive-only by default, offscreen rows skipped, dialog-scoped, default cap 800 | Flat JSON of **every** walked element (layout groups included) with frames/actions/help strings, default cap 1,000, depth 14 — unless the agent already knows to pass `interactive_only`/`prune_layout`/`query`. On huge apps the agent pays parse/context cost every iteration or spends a narrowing re-snapshot (+1 call) | Smarter defaults (§3.3): `prune_layout:true` and offscreen/zero-frame hiding **by default** (records still stored, just not displayed — ids remain act-able); keep `interactive_only` opt-in for full trees. Add display-only `diff:true` vs previous snapshot in-session (new/changed/removed summaries) for verify loops — store is still replaced wholesale, so the stale-id model is untouched, but verify payloads shrink to the delta (browse A's standout feature) |
| G16 | **OCR fallback absent** | `ocr:"auto"` default: apps exposing little AX get Vision-OCR text elements with clickable ids in the *same* snapshot | No OCR path: canvas/custom-drawn apps force screenshot (+zoom) + pixel→point maths + coordinate click = 3–4 calls where munim spends 1 snapshot + 1 id-click (and G12's missing mapping makes the coordinate path worse) | v2 candidate (already on coreuse roadmap): `get_app_state{ocr?:"auto"\|"always"\|"never" default "auto"}`; OCR pseudo-elements accept click/hover/right_click/drag only (munim semantics), clearly flagged `via:"ocr"` in records |
| G17 | **Deny-list / confirm gates cost retries** (intentional safety trade — count honestly) | Policy file: ask/block/foreground per app, session-scoped allow after one confirm dialog; no per-title confirm on click; `cmd+q` ungated (docs warn) | `SAFETY_DENIED_APP` unless `allow_denied_app:true` **on that call**; destructive-titled elements (`^(delete\|remove\|…)` regex) need `confirm:true`; `cmd+q`-family chords need `confirm:true` ([Safety.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/Safety.swift), [KeyCodes.swift:64](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/KeyCodes.swift:64)). First encounter in each class costs a failed call + retry | **Keep the gates** (server-enforced safety is the point), remove the *retry* cost: snapshot records gain `flags:["destructive"]` when the title matches (agent passes `confirm` pre-emptively, 0 retries); `press_key` schema description names the gated chords (already in error text — good); deny errors already name the override flag. One-time learning cost falls to zero for click, stays 1 for first `cmd+q` |
| G18 | **Cross-session stale ids** | No desktop sessions (per-process store) — transfer agents implicitly share one store | Named `session_id` stores are isolated (better), but ids are only act-able in their own session; an agent that snapshots under `session_id:"task-1"` and acts without it gets `ELEMENT_STALE` and must re-snapshot (+1) | Error hint only (no cross-session acting — isolation preserved): `ELEMENT_STALE` details add `known_in_sessions:[...]` when the id exists in another live session. Retry with the right `session_id` = +1 call but 0 snapshots; default-session agents (munim-style) unaffected |
| G19 | **`clipboard_read/write` absent** (deliberate) | `clipboard_write` + Cmd+V is munim's documented escape hatch for fields rejecting `set_value`/`type_text` (overwrites user clipboard, not restored) | No clipboard tools (README: secret-leak surface, excluded by design). For the rare field that rejects both AX-set and unicode typing, the munim playbook is unavailable — though coreuse's internal `set_value` fallback covers most such cases in 1 call (G6) | Keep excluded by default. If parity is ever needed: `paste_text{element_id?/match?, text}` server-side (set pasteboard → Cmd+V to pid → restore prior plain-text clip), 1 call, nothing secret returns to the agent. Not a top-5 item |

---

## 3. Fix designs (exact params)

### 3.1 `match` targeting — kills the snapshot-before-every-act tax (G1)

New optional param on `click`, `right_click`, `hover`, `scroll`, `set_value`,
`select_text`, `type_text` (focus target), `press_key` (focus target), and
`drag` (as `from_match`/`to_match`):

```jsonc
click {
  element_id?: string,          // existing; mutually exclusive with match and x/y
  match?: {
    query: string,              // case-insensitive substring over role/title/description/value (same haystack as get_app_state query)
    role?: string,              // e.g. "AXButton" — narrows candidates
    index?: integer             // 0-based among matches; required only when >1 match
  },
  x?: number, y?: number,       // existing coordinate path, unchanged
  return_state?: boolean, state_query?: string, settle_ms?: integer, ...
}
```

Server semantics (preserves the stale-id model — nothing here lets a
cross-call id skip revalidation):

1. If `match` present and `element_id` absent: run the targeted walk for the
   target app/session (query-first, §3.3), which *replaces* the session
   snapshot exactly like an explicit `get_app_state{query}` — generation
   bumps, fingerprint stamped on every stored element (§3.6).
2. Resolve candidates: filter by `role` if given. 0 → `TARGET_NOT_FOUND`
   with up to 5 `near_matches` (best token-overlap titles + ids). >1 and no
   `index` → `TARGET_AMBIGUOUS` with up to 10 `{id,title,role,frame}` — the
   agent's retry is `click{element_id}` with **no new snapshot**.
3. Exactly 1 (or valid `index`) → act through the existing `session.lookup`
   path (fingerprint rechecked against the just-stamped meta). Result echoes
   `resolved_element_id` + `snapshot_id` + `generation`, like all coreuse
   action results today.

Browse precedent: exactly-one selector with named blocker on failure
([REVERSE_BROWSE.md §8.2](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/browse/REVERSE_BROWSE.md)). Both `match` and
`element_id` given ⇒ `INVALID_PARAMS` (munim's "element_id xor x+y, never
both" convention, extended).

### 3.2 Unified settle / wait-for contract (G3, G14)

```jsonc
// on every action tool + run_steps (top level):
return_state?: boolean
state_query?: string          // filter the appended snapshot (munim semantics)
settle_ms?: integer           // default 2000, max 5000; 0 = legacy instant snapshot
wait_for_query?: string       // if set, poll until this matches (AX-query semantics)
wait_timeout_ms?: integer     // default = settle_ms, max 10000

// standalone:
wait { app?/pid?, seconds?, ms?, until_query?: string, timeout_ms?: integer }
get_app_state { ..., wait_for_query?: string, wait_timeout_ms?: integer }
```

Polling algorithm inside `appendReturnState` (and `wait`/`get_app_state` when
`until_query`/`wait_for_query` set): snapshot → if `wait_for_query` matches,
done; else if tree fingerprint (element count + hash of role/title/value over
interactive records) unchanged from previous poll and ≥150 ms elapsed, done;
else sleep 100 ms and repeat until `settle_ms`/`wait_timeout_ms` expires.
Timeout is **data**: result gains `settle:{met:false, waited_ms, timed_out:true,
observed_count}` (browse `met:false`+`observed`) and the action's own success
stands — the agent re-observes instead of blind-repeating a non-idempotent act.
Only the final poll's snapshot remains in the store; its ids are the returned
ones. This replaces munim's "wait ≤2 s" with an early-exit version: idle apps
settle in ~150–300 ms, async apps no longer cost an extra `wait`+snapshot pair.

### 3.3 Query-first snapshot + smarter display defaults (G2, G15)

```
get_app_state {
  app/pid/bundle_id, session_id?,
  query?: string,                 // searches whole tree; max_elements caps MATCHES (default 800)
  max_elements?: integer,         // no-query: walk/display budget (default 1000, max 5000); with query: match cap
  max_depth?: integer,            // default 18 (munim), max 20+
  interactive_only?: boolean,     // unchanged
  prune_layout?: boolean,         // default true (was false)
  offscreen?: boolean,            // default false: hide records whose frame is outside their window's frame or zero-size
  scope?: "dialog"|"window"|"all",// default "dialog": if a sheet/dialog/menu window exists, walk only it (+ note field)
  window/window_index?: integer,  // actually limit roots (handler already does; fix schema text that claims otherwise)
  diff?: boolean,                 // display-only delta vs previous snapshot in this session
  wait_for_query?, wait_timeout_ms?
}
```

Implementation notes: store *every* walked element (current behaviour —
filtered-out ids stay act-able, a quiet coreuse win worth keeping); filtering
is display-only. `diff` compares against the previous snapshot's records
(kind/title/value/frame) kept in `SessionState` before `replaceSnapshot`;
returned diff lines carry **new** snapshot ids. Walk safety ceiling with
query: stop after `max_elements` matches or ~20,000 visited; both set
`truncated:true` with counts — honesty counters already exist, feed them.

### 3.4 Working-app defaults + no forced activation (G4, G6)

Target-pid resolution order for `press_key`, `type_text` (no element),
`scroll` (no element), coordinate `hover`/`click`: explicit `pid`/`app` →
`session.lastPid` → frontmost. `scroll` fallback point: centre of the
`lastPid` app's main window instead of `NSScreen.main` centre.

Activation becomes opt-in everywhere except the explicit `activate_app` tool:

```jsonc
type_text  { ..., activate?: boolean /* default false */ }
set_value  { ..., activate?: boolean /* default false; fallback tries pid-posted events first */ }
select_text{ ..., activate?: boolean /* default false */ }
press_key  { ..., activate?: boolean /* default false */ }
```

`set_value` fallback order: AX set → AX-focus + select-all + unicode events
posted to pid (no activation) → read back `AXValue`, return
`{via:"focused-type", verified:true|false, value_chars}`; only when
`activate:true` may the fallback call `AppLifecycle.activate`. `type_text`
with `element_id` keeps AX-focus-then-type; verification available via
`return_state`. `select_text` tries `AXSelectedTextRange` for both partial
ranges and select-all (`start` default 0, `length` default to-end) before
touching Cmd+A; result reports the actual selected range read back.

### 3.5 `press_key` vocabulary completion (G5)

In [KeyCodes.swift](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/KeyCodes.swift):

- Letters: add `b:11, c:8, m:46, n:45, v:9, x:7, z:6` (standard macOS vk codes).
- Named: add `insert`, `f13`–`f20`, `arrowup/arrowdown/arrowleft/arrowright`
  (aliases of `up/down/left/right`), `spacebar`→`space`.
- Shifted single chars: uppercase letter token ⇒ base vk + `.maskShift`;
  symbols `!@#$%^&*()_+{}|:"<>?~` ⇒ base punctuation vk + Shift. Prevents the
  current silent wrong-key behaviour for `"A"`.
- Schema: advertise `modifiers?` array (handler already supports) alongside
  chord strings; document gated chords (`cmd+q` needs `confirm:true`).
- Sequences: `keys?:string[]` (xor `key`) pressed in order, `count?:int`
  (1–50, repeat whole sequence), optional `element_id`/`match` focus-first.
  Result echoes `pressed:[{key,vk,flags}]` + resolved `pid`/`target_source`.

### 3.6 Fingerprint strengthening (G7)

`ElementMeta` gains `desc`, `identifier`, `valueKind`. `SessionState.lookup`
fails `ELEMENT_STALE` with `details.changed_field` when live title/desc
(both non-empty) differ from snapshot, or live frame centre drifts beyond
tolerance (e.g. >100 pt or >50% of element size — layout animations settle
inside `return_state` polling, §3.2, before the agent acts). After successful
`set_value`/`type_text` **on** an element, re-stamp its meta from the live
element so a follow-up action on the same field in the same snapshot stays
valid (this is what makes multi-action `run_steps` on one field keep working
under a stricter fingerprint).

### 3.7 `launch_app` fusion + resolution (G8)

```jsonc
launch_app {
  app?: string, bundle_id?: string, name?: string, path?: string,  // exactly one required (schema-enforced)
  wait_seconds?: number,   // default 10, max 30; 0 = fire-and-return (no semaphore wait)
  activate?: boolean,      // default false — advertise it (handler already reads it)
  return_state?: boolean, state_query?: string, settle_ms?: integer  // NEW: append first-window snapshot
}
```

Name search: stem prefix-match over `*.app` bundles found recursively
(depth ≥2) under `/Applications`, `/System/Applications`, `~/Applications`
(covers `Utilities`-nested apps); ambiguous ⇒ list matches, guess none
(current behaviour, keep). Already-running with multiple instances ⇒
`{pid (window-owning preferred), instances:[{pid, main_window_title,
window_count}]}`.

### 3.8 Click pre-flight + toggle readback (G10)

In the events fallback of `handleClick`: (1) if the element offers
`AXScrollToVisible`, perform it and re-read the live frame; (2) hit-test the
centre point against the target app — covered ⇒ `TARGET_COVERED` with
`details.covering` (role/title of the hit element), nothing posted;
(3) toggle readback on both paths: result carries `toggle_before`,
`toggle_after`; unchanged ⇒ `TOGGLE_UNCHANGED` error (existing code, both
paths). Advertise `click_count` (1|2) in schema; keep `double` as accepted
alias. Snapshot records gain `destructive:true` flag (G17) from the same
regex `Safety` already applies.

### 3.9 Screenshot mapping contract (G12)

Every capture (display/window/zoom) returns `mapping_note` +
`pixels_per_point` + origin in points: display (exists today), window
(`frame` from `SCWindow.frame`, scale = `img.width / frame.width`), zoom
(rect points + `scale = img.width / rect.width` after downscale). Defaults:
longest side 1400 px (munim `max_width` parity; keep `max_dimension` as
accepted alias), `quality` advertised for jpeg/png both.

### 3.10 `run_steps` coherence (G13)

Schema gains top-level `return_state`, `state_query`, `settle_ms`,
`wait_for_query`, `wait_timeout_ms` (handler already honours the first two).
Per-step `return_state:true` ⇒ step error `INVALID_PARAMS` with hint
"put `return_state` on `run_steps`, not on a step" (adopts munim's prose,
rejects its contradictory JSDoc in the safe direction) — prevents silent
mid-run id invalidation. Per-step `expect_query?:string`,
`expect_timeout_ms?:int`: after the step, server polls (§3.2) and the step
result carries `expect:{met, waited_ms}`; unmet ⇒ step `ok:false` with
observed matches attached (stop-on-error then applies consistently).
Screenshot steps: write PNG to a temp path and return `{image_path, meta}`
(ScreenCaptureKit output is server-local anyway); `include_images:true` on
the run returns inline images as today for direct calls.

---

## 4. Intentional trades (keep, but stop paying twice)

These coreuse behaviours cost calls vs munim **by design**; the fixes above
remove the retry tax without weakening the gate:

- **Secure fields** (`SAFETY_SECURE_FIELD`, snapshot redaction): parity with
  munim's refusal (different env var name; agents transferring the munim flag
  name will fail once — document `COREUSE_ALLOW_SECURE_FIELD_INPUT` in the
  error, already done).
- **Deny-list apps** (`allow_denied_app` per call vs munim's session-scoped
  policy allow): first-touch cost is 1 failed call; the error already names
  the override. Acceptable; do not add session-scoped auto-allow.
- **Destructive-title / `cmd+q` confirm**: keep. G17's snapshot `destructive`
  flag reduces click retries to zero in the common path.
- **No clipboard, no `browser_*` in v1**: keep the exclusion rationale, but
  note in the README tool table that Chrome tasks take the desktop-AX path
  until v2 — benchmark expectations should be set accordingly (loop F).

---

## 5. Top-5 call-reduction fixes (ranked)

1. **`match` targeting on all element actions (§3.1, G1).** Turns the
   dominant loop from snapshot→act (2 calls, more when the snapshot misses)
   into act-by-description (1 call), with `TARGET_AMBIGUOUS` near-match lists
   making even the retry snapshot-free. Server-side resolution + existing
   fingerprint lookup means the stale-id safety model is *strengthened*, not
   bypassed: resolution and validation happen in the same call against the
   live tree. **Saves ≥1 call on every find→act→verify iteration** — the
   highest-frequency loop in any computer-use task. (Browse's
   ref-or-exactly-one-selector is the proven shape.)

2. **Settle/`wait_for_query` return-state contract, on all actions (§3.2,
   G3+G14).** Adds the missing `return_state` to `hover`/`scroll`/
   `select_text`, gives every `return_state` an early-exit settle poll and a
   wait-until condition, and returns timeouts as data. Removes the
   `wait`+snapshot (+2) tax after every async UI change and the hover/
   scroll/select extra snapshot (+1 per loop). Typical added latency
   ~150–300 ms; typical saving 1–2 calls per action.

3. **Query-first `get_app_state` + smarter defaults (§3.3, G2+G15).**
   Query searches past the walk budget (matches capped, munim semantics),
   layout/offscreen hiding and dialog scoping become defaults, depth 14→18,
   `diff` display mode for verify loops. Eliminates the
   re-snapshot-at-5,000 rescue call on large trees (Chrome, IDEs, Finder
   windows with many items) and shrinks every snapshot payload — fewer calls
   *and* less wall-time/context per call.

4. **Working-app targeting + no forced `activate` (§3.4, G4+G6).**
   `press_key`/`type_text`/`scroll`/coordinate actions default to
   `session.lastPid` instead of the user's frontmost app; `type_text`/
   `set_value`-fallback/`select_text` stop activating on every call (opt-in
   `activate:true` + verified readback instead of silent `set:true`).
   Removes the defensive `activate_app`+repeat-`pid` tax (+1 call and a
   focus theft per background-app loop), up to 150 ms/call of activation
   polling, and an entire class of wrong-window keystrokes that today cost a
   wasted call plus recovery.

5. **`press_key` vocabulary completion + sequences (§3.5, G5).**
   Add the missing `b c m n v x z` (every `cmd+c/v/x/z/b/n/m` chord currently
   fails outright), `f13–f20`, `insert`, arrow aliases, shifted-char handling
   (stops silent wrong-key `"A"` → `a`), and `keys[]`/`count` sequences
   (Tab-Tab-Return in 1 call instead of 3). Smallest diff of the five —
   one table plus a parser branch — and it un-breaks the most common
   shortcuts in computer-use workflows. Runner-up: `launch_app`
   `return_state` fusion (§3.7, cold-start 2→1 calls) and click pre-flight
   (§3.8, eliminates scroll-then-retry detours).
