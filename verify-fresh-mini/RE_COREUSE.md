# RE_COREUSE — coreuse macOS computer-use server, read-only source audit

- Source audited on Mac Mini: `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/`
  - `Package.swift:1-20` (macOS 14, AppKit/ApplicationServices/CoreGraphics/ScreenCaptureKit/ImageIO)
  - `Sources/Coreuse/*.swift` — 3,359 lines total: AXClient 381, Actions 1095, AppLifecycle 289, Background 147, EventPoster 173, KeyCodes 91, MCPServer 94, Models 188, Safety 146, Screenshotter 154, Tools 524, main 57.
- Installed binary checked read-only (protocol only, no GUI driving): `~/.local/bin/coreuse`, universal Mach-O, 1,409,008 bytes. Piping `initialize`+`tools/list` on stdin returned exactly the 20 source-declared tools (`Tools.swift:34,37,40,43,48,52,66,72,76,80,85,90,95,99,104,108,112,117,121,124`). No `aside`/`munim` binary was run; no app was launched/clicked for this audit.
- Method: static reading + `grep -n` line evidence only. Labels: **[CONFIRMED]** = directly shown in code at cited lines; **[INFERRED]** = consequence/mechanism reasoned from that code (not observed live here).
- Process model: single-threaded stdio loop, `main.swift:44-55` blocks in `readLine`-equivalent chunk reads and dispatches synchronously via `MCPServer.handle` (`MCPServer.swift:48-53,60-93`). There is **no AXObserver / notification subscription anywhere** (`grep AXObserver|Notification` = 0 hits; only comments at `Tools.swift:218,259-260` say munim uses observers and coreuse "approximates"). Background threads exist only for (a) walk parallelism, (b) async launch warm-up, (c) the +8s late-restore thread. The main thread never pumps a runloop — code explicitly relies on that fact (`Background.swift:24-28`, `AppLifecycle.swift:23-27`).

---

## 1. Launch path — `launch_app`

### 1.1 Entry and timing constants [CONFIRMED]

| Constant | Value | Evidence |
|---|---|---|
| `wait_seconds` default / clamp | 10s, clamped 0…30 | `Tools.swift:211` `min(max(a.double("wait_seconds") ?? 10, 0), 30)` |
| Outer launch poll deadline | `max(waitSeconds, 0.3)` | `AppLifecycle.swift:262` |
| Outer poll interval | 25 ms | `AppLifecycle.swift:278` |
| First-window wait cap | `min(waitSeconds, 3)` s, 25 ms poll | `AppLifecycle.swift:234,266,271` calling `151-166` |
| `wait>=0` already-running path | also `min(wait,3)` window wait | `AppLifecycle.swift:233-234` |
| Post-launch `resolve()` retry (all later calls) | 1.5 s deadline, 25 ms poll, only on `APP_NOT_FOUND/APP_NOT_RUNNING` | `AppLifecycle.swift:78-88` |
| Async warm snapshot | fire-and-forget, `max_elements:800` | `Tools.swift:223-229` |

### 1.2 How it polls / returns [CONFIRMED]

1. Resolve target URL — `AppLifecycle.launch` `177-222`:
   - `path`: `expandingTildeInPath` (`180-181`), no existence check before `openApplication`.
   - `bundle_id`: `urlForApplication(withBundleIdentifier:)` (`182-186`), nil → `APP_NOT_FOUND`.
   - `name`: first tried as bundle id (`188`), then literal `<name>.app` in `/Applications`, `/System/Applications`, `~/Applications` (`191-195`), then unique case-insensitive prefix/exact stem fallback (`197-214`); >1 prefix match → `APP_NOT_FOUND` "Ambiguous…" listing candidates; 0 → `APP_NOT_FOUND` (`216-218`).
   - Handler-side, `Tools.swift:212-217` decides bundle-vs-name by presence of `bundle_id` or a `.` in the string.
2. Already-running short circuit (`231-237`): match by bundle id of the resolved URL's `Bundle(url:)`. If `waitSeconds>0`, `waitForFirstWindow(min(wait,3))`, then return with `alreadyRunning=true` — **but [CONFIRMED] `handleLaunchApp` (`Tools.swift:230-232`) never surfaces `alreadyRunning` in its result object** (`pid,name,is_active,running,bundle_id` only).
3. Fresh launch (`239-288`): `NSWorkspace.OpenConfiguration` with `config.activates = activate` (`240`, default false = background-first). `openApplication` completion callback is **not** awaited — it only stamps a lock-guarded `LaunchBox{pid,error}` (`245-260`), with an explicit comment that the LS callback "fires late, when the app is fully ready" (`241-244`).
4. Poll loop (`262-279`, 25 ms): return as soon as **either** the callback pid resolves via `runningApp`, **or** a running app with the cached bundle id appears — in both cases after `waitForFirstWindow(pid, min(wait,3))`. (First-CG-window semantics, below.)
5. `waitForFirstWindow` (`151-166`): polls `CGWindowListCopyWindowInfo([.optionOnScreenOnly])` every 25 ms for `kCGWindowLayer==0 && ownerPID==pid`; returns void, **silent on timeout** (`154`: `timeout<=0` returns instantly; no Bool/out-param). So [CONFIRMED] launch can return `describe(a)` having seen no window at all, whenever the pid resolves first — the 3 s window wait is best-effort, not a gate.
6. Loop exit (`280-288`): if a final pid resolves, return it regardless of window; if `waitSeconds==0` → throw `LAUNCH_STARTED` (an `isError` tool result despite a successful start, `282-285`); else `TIMEOUT` (`287`). A callback launch error throws `APP_NOT_FOUND` "Launch failed: …" (`274-276`) — checked inside the loop after pid/bundle probes.
7. Async warm (`Tools.swift:218-229`): if `wait>0`, after returning, `DispatchQueue.global(.utility).async { snapshotObject(max_elements:800) }`. Serialized by `session.snapLock` (`Tools.swift:250`, `Models.swift:146-148`), so an immediate `get_app_state` queues behind the warm walk, then cache-hits — if its cache key matches (see §2.1). Warm errors are discarded (`_ =`).

### 1.3 Failure modes [CONFIRMED]

- `APP_NOT_FOUND`: bundle id not installed, name not found, ambiguous prefix, or LS launch error (`185,212,217,275`).
- `TIMEOUT` (`287`): pid never appeared within `waitSeconds`. Note the nested-wait structure: once a pid *does* appear, `waitForFirstWindow` can spend up to a further `min(wait,3)` inside that loop iteration before returning (`266,271`) — for a windowless/accessory app that is 3 s of pure poll, then success anyway.
- `LAUNCH_STARTED` (`283`): only for `wait_seconds:0`; the loop breaks after one probe (`277`) — despite the 0.3 s floor in the deadline (`262`), `wait==0` breaks immediately.
- `PERMISSION_ACCESSIBILITY_REQUIRED`: `requireAX()` gate, `Tools.swift:210` → `Models.swift:24-29`.
- Dead code [CONFIRMED]: `waitUntilResolvable` (`AppLifecycle.swift:168-175`) is defined and never called (sole grep hit is its definition).

### 1.4 [INFERRED] notes

- Warm-up is usually wasted unless the next snapshot is default-shaped: warm key is `pid|-1||true|false|false|800|14` (interactive-only default), while a `full=true`/`detailed`/different-`max_elements` first snapshot misses (§2.1). It also bumps `generation` and replaces the session element store (`Models.swift:151-157` via `Tools.swift:274`) — launching a second app mid-session therefore expires the first app's element ids even though launch is not itself a mutation of that app.
- Because return is at first CG window *presence*, not AX readiness, the very next `get_app_state` may walk a half-built tree; the 1.5 s `resolve()` retry (`78-88`) covers pid-registration lag but not in-app UI construction.

---

## 2. Snapshot / state path — `get_app_state`, cache, settle

### 2.1 Cache: 4 s TTL, generation-pinned, keyed [CONFIRMED]

- Storage: per-session `snapCache: [String: SnapCacheEntry]` (`Models.swift:112-120,145`), entry = result object + element store + meta + pid/bundle + generation + timestamp.
- Key (`Tools.swift:258`): `pid|windowIndex|query|interactiveOnly|detailed|prune|maxElements|maxDepth`. Anything not in the key (e.g. `force_fresh`, app name string) does not distinguish entries.
- Hit condition (`262-272`): `!forceFresh && entry exists && entry.generation == session.generation && age < 4.0s`. On hit the stored element store/meta/lastPid are *restored into the session* (`265-268`) and the stored object is returned with `cached:true, cache_age_ms`. Generation is **not** bumped on a hit.
- `force_fresh` (`Tools.swift:339` → `249,262`): bypasses lookup only; the fresh result is still stored (`320-323`).
- Invalidation [CONFIRMED]: after *every* dispatch, `MCPServer.swift:68,84,89` clears the whole session cache if the tool is in `mutatingTools` (`Models.swift:123-125`: click/right_click/hover/drag/scroll/set_value/select_text/type_text/press_key/activate_app/launch_app/close_window) **except** `launch_app` (explicit carve-out, to preserve the warm entry). `run_steps` re-implements the same rule per step (`Tools.swift:490,500,505`). Clearing happens on failure too (`84,89`), and happens *after* the handler returns — see §6/I-2 for the return_state consequence.
- Every non-cached snapshot calls `replaceSnapshot` (`Tools.swift:274`, `Models.swift:151-157`): `generation+=1`, element store wiped. Hence ids expire on every fresh snapshot, and a hit requires the generation to be unchanged since the entry was stored.

### 2.2 Settle / wait strategy: fixed sleeps, no notifications [CONFIRMED]

- `appendReturnState` (`Tools.swift:352-382`): `settle_ms` default **80 ms**, clamped 0…2000 (`361`), unconditional `Thread.sleep` (`362`) *before* the snapshot, then a `forceFresh` snapshot (`363`). If `state_query` is given and unmatched, up to 2 retries of sleep 250 ms + fresh snapshot (`374-378`). No AX notification, no poll-for-idle — the sleep is paid even if the UI settled instantly.
- Inconsistent sibling [CONFIRMED]: top-level `run_steps` `return_state` (`Tools.swift:516-521`) takes a `forceFresh` snapshot with **no settle sleep at all**.
- `wait` tool (`Tools.swift:453-462`): plain bounded sleep, max 30 s.
- No observer anywhere (§0). "Settled" is therefore never observed; worst case is a snapshot of a mid-transition tree, mitigated only by the `state_query` retry loop when the caller supplies a query.

### 2.3 Walk cost drivers [CONFIRMED]

- Budgets: `COREUSE_AX_TIMEOUT` default **2.0 s/element IPC** (`AXClient.swift:8-12`, applied per app/window/node `112,206,295`); `COREUSE_WALK_TIMEOUT` default **6 s** wall clock (`187-191`, checked per level `281-283` and per chunk `288`, abort flag `337-339`); `COREUSE_AX_WORKERS` default **8**, clamped 1…8 (`247-252`).
- Caps (`Tools.swift:251-252`, `AXClient.swift:200,257`): `max_elements` default 800 (clamp 1…5000), `max_depth` default 14 (clamp 1…20). When a filter is active (query or interactive-only — the default), `scanCap = min(max(maxElements*4,1500),8000)` nodes *visited*, while `matchLimit = query ? min(maxElements,200) : maxElements` caps *returned matches* (`200,257`). Unfiltered: visited cap = `maxElements`. Truncation reasons surfaced honestly: `scan_cap|match_limit|walk_timeout` with `dropped_queued` (`AXClient.swift:275-283,343-376`; `Tools.swift:310-319`).
- Per-node IPC: **one** `AXUIElementCopyMultipleAttributeValues` per node with 9 attrs slim / 11 detailed (`AXClient.swift:91-103,232-234,297`), level-synchronous BFS in `DispatchQueue.concurrentPerform` chunks of `workers` (`287-336`). [CONFIRMED] position/size/value/enabled/focused are fetched for *every* node in that single IPC even though frame is only *stored* for interactive/root/detailed nodes (`318-325`); `detailed` adds a second IPC (`AX.actionNames`, `329`) plus help/identifier slots. Children fallback `AXChildrenInNavigationOrder` only at depth<2 (`331-333`).
- Serial pre-pass: per-window title/frame/main/windowID (`209-220`) — `windowID` goes through private `_AXUIElementGetWindow` (`Background.swift:20,41-45`).
- Post-filter (`Tools.swift:282-302`): store keeps *every walked* element (`AXClient.swift:364-367`), output keeps seeds (query hits / interactive roles) plus ancestors. Values truncated to 300 chars (`Models.swift:89-92`; `AXClient.swift:312,350-351`), secure values replaced with `••••••` (`308-310`).
- `frontmostPid()` cost: iterates **all regular apps** issuing an `AXFrontmost` AX read each (`Background.swift:29-35`); called by `list_apps` (`AppLifecycle.swift:44`), every `withKeyWindow` (`Background.swift:138`), `isFront` checks sprinkled through actions. `list_apps` itself is one `CGWindowListCopyWindowInfo` grouped by pid (`AppLifecycle.swift:51-63`, cap 200 apps `50`) — cheap by design.

---

## 3. Action paths

### 3.0 Shared machinery [CONFIRMED]

- **`Background.withKeyWindow(pid)`** (`Background.swift:137-146`): SkyLight `SLPSPostEventRecordTo` records (`17-20,71-81`) make the target window *key* without activating the app (`moveKeyFocus 83-89`: resign old 0x0d/0x02, focus new 0x01, activate-window records 0x01/0x02); fixed **5 ms** sleep (`143`); handed back in `defer`. No-op if target already frontmost or SkyLight symbols missing (`139-141`).
- **Event stamping** (`EventPoster.swift:9-27`): mouse/scroll events get `mouseEventWindowUnderMousePointer(+ThatCanHandleThisEvent)` = window id, then `postToPid`; **12 ms sleep after every posted mouse event** (`26`). Key events stamped via `NSEvent.keyEvent(windowNumber: focusedWindow)` → `cgEvent.postToPid` (`88-111`).
- **`resolveTarget`** (`Actions.swift:64-135`) — shared by click/hover/drag/scroll/set_value/select_text/type_text (+`to_match`):
  - `element_id` path: `session.lookup` (`Models.swift:158-175`) — live role fingerprint, empty/mismatched role → `ELEMENT_STALE` (fail-closed).
  - `match{query?,role?,subrole?,index?}` path: needs query/role/subrole (`73-75`); app from args else session `lastPid` else error (`77-83`); **fresh forced snapshot** with `max_elements` default **120** (`84-86`) — note: much smaller than the 800 default elsewhere, so `scanCap` floors at 1500 (`AXClient.swift:200`); role-only match uses `full=true` (`85`). Ranking: tier = (exact-label?0:2)+(interactive?0:1) (`100-104`), sort by (tier, walk index) (`111`); top-tier tie without `index` → `MATCH_AMBIGUOUS` with candidates (`120-129`), out-of-range index → `ELEMENT_NOT_FOUND` (`113-117`), none → `ELEMENT_NOT_FOUND` (`106-110`). Pick is re-looked-up (`133`).
  - Side effect [CONFIRMED]: the match snapshot replaces the session store/generation — previously held ids die (documented `Tools.swift:31`).
  - Plus `revalidateRole` immediately before acting (`Actions.swift:139-145`) in click/set_value.
- **`workingPid`** (`Actions.swift:38-46`): explicit pid → session last snapshot pid (if still running) → frontmost. Used as the default target for coordinate/keyboard actions.

### 3.1 Click / right_click tiers [CONFIRMED] — `handleClick` `Actions.swift:171-268`

Element path (after deny/confirm/enabled/revalidate, `185-193`):

| Tier | Route | Evidence |
|---|---|---|
| 1a | right-button + `AXShowMenu` ∈ live actions → `AXPerformAction` (`via=ax-menu`) | `202-203` |
| 1b | left, single, `AXPress` ∈ actions → AXPress (`via=ax-press`); checkbox/radio readback | `204-219` |
| 1c | left, single, `selectRowAX`: walk ≤4 parents to `AXRow`, set `AXSelected` (`via=ax-select-row`) | `221-223`, `155-167` |
| 2 | synthetic events at **live** center (no live frame → `ELEMENT_STALE`, meta frame deliberately unused), inside `withKeyWindow` (`via=events`) | `224-235`, `10-15` |

Details that matter:
- Enabled state must be *readable*, else `ACTION_UNSUPPORTED` (unknown ≠ enabled) (`187-192`).
- Actions list comes from snapshot meta only if populated; slim walks don't populate it (`AXClient.swift:326-330` detailed-only), so click usually pays a fresh `AX.actionNames` IPC (`201`).
- Toggle verification is asymmetric [CONFIRMED]: AXPress path reads back **immediately, no sleep** (`205-217`); events path sleeps **80 ms** first (`237`). Both throw `TOGGLE_UNCHANGED` when value unchanged and wasn't already on (`212-217,241-246`) — note the `alreadyOn` carve-out means a swallowed press on an already-on checkbox passes silently.
- Events path: `EventPoster.click` = move + (down+up)×count, 12 ms/post + 80 ms/click (`EventPoster.swift:49-60`); window = `_AXUIElementGetWindow` else `windowAt(point,pid)` CG lookup (`230-231`; `Background.swift:60-69`).
- Coordinate path (`250-264`): `workingPid` + denyCheck, then `withKeyWindow{click}` — same event machinery, no AX tier. Middle/right/multi-click on an element skip tiers 1b/1c entirely (guarded `clickCount==1`, `buttonRaw=="left"`) and go straight to events (`204,221`).

### 3.2 Hover / drag / scroll [CONFIRMED]

- **hover** (`272-300`): move only, window-stamped; **no `withKeyWindow`** (`283,293`). denyCheck on meta pid or working pid.
- **drag** (`318-351`): from-element/match/coords (`from_x/from_y` aliases `329`) → to-element/`to_match`/coords (`x1/y1` or `to_x/to_y`, `339`). `to_match` is a *second* full `resolveTarget` = second forced snapshot (`332-337`, `86`). Delivery: `withKeyWindow{ EventPoster.drag }` (`344`): move, down, **10 interpolated steps × 16 ms** (+12 ms/post), up (`EventPoster.swift:62-73`). denyCheck covers only the **from** side (`342`) — see §4.3.
- **scroll** (`355-390`): element centre / x,y / main-screen centre fallback (`366-373`); direction→signed lines, clamp 1…100 default 5 (`374-383`); one wheel event, **no `withKeyWindow`** (`385`; `EventPoster.swift:76-82`). denyCheck runs twice on the element path (`361` and `384`) — harmless duplication.

### 3.3 press_key tiers [CONFIRMED] — `handlePressKey` `1006-1095`, `pressOneKey` `864-989`

Single-keyform pre-flight: parse (`KeyCodes.swift:37-70`; uppercase raw token ⇒ Shift `59-65`), `modifiers:[...]` merge (`1059-1072`), destructive-chord gate cmd+q (`1077-1080` → `KeyCodes.swift:88-90`), pid resolve (`1081-1087`), denyCheck (`1088`). Sequence form `keys:[...]`: cap 100 (`1013`), **whole sequence pre-validated before any press** incl. per-entry destructive check (`1029-1039`), then pressed in order, stop-on-error reporting `completed_vias/failed_index` (`1041-1052`). Each entry individually pays the front-restore logic of §5b — a `keys:["cmd+n","cmd+n"]` can pay the creating-chord poll twice [CONFIRMED by `1044` calling `pressOneKey` per entry].

`pressOneKey` delivery order (note: **contradicts README:102-104**, which claims menu-first):

1. **Secure gate**: single-char, no cmd/ctrl/alt, focused element secure → `SAFETY_SECURE_FIELD` (`879-883`).
2. **AXConfirm/AXCancel probe** — only Return/Escape (vk 36/53), no flags, target *not* frontmost, focused element exposes the action (`886-900`); destructive focused title needs `confirm` (`891-894`). Comment admits "two slow AX round-trips" (`884-885`).
3. **Window-stamped pid events first** (`905-914`): inside `withKeyWindow`, frontmost → plain `pressKey`, else `pressKeyStamped` (requires `focusedWindowID>0`, `EventPoster.swift:88-90`). Rationale in code: menu AXPress from a bare CLI process "can report success yet be ignored" (`902-904`).
4. **Menu-item fallback only if stamped posting failed** (`915-920`): cmd/ctrl single-char only; menu-bar walk by `AXMenuItemCmdChar/Modifiers` (`831-857`), depth ≤4, cache per pid **60 s TTL** (`837`), cold scan "~200 AX calls" (`827`); press inside `withKeyWindow`. Cache evicted after *every* menu attempt, success or not (`919`).
5. Else `EVENT_NOT_DELIVERED` (`921-923`).

### 3.4 type_text / set_value verification [CONFIRMED]

`type_text` (`722-813`):
- `replace:true` delegates wholesale to `set_value` (`728-735`).
- Targeting: element/match (secure check `744`, deny `745`, AX-focus `746`) → explicit app/pid (deny `751`, live focused-secure check `753-755`) → `workingPid` (deny `761`).
- `insertTarget` = targeted element, else focused element if its role is a text role (`768-770`); second live secure check (`771-773`).
- Background AX insert (`787-788`): `tryAXInsert` (`993-1002`) — settable check on `AXSelectedText`, focus, set selected text (replaces selection), **30 ms** sleep, readback `contains(text)`.
- Key-window fallback (`790-802`): snapshot `beforeVal`, `withKeyWindow{ focus; typeKeysStamped }` (per-char stamped keycode events, 2 ms/char, `EventPoster.swift:134-146`), then **`pollValueLanded`: 8 polls × 100 ms = 800 ms** (`51-59`), success if value contains text *or changed at all*; failure → `EVENT_NOT_DELIVERED` "after 800ms" (`797-799`). If `insertTarget==nil` there is **no verification at all** — `verified` stays false but call succeeds (`795-801,806`).
- `activate:true` path (`775-786`): activate (150 ms poll), AX-insert, else focus+`typeKeysStamped`; readback polled but result only recorded in `verified`, **not enforced** (`783-785`). Frontmost is changed by design here.
- `submit:true` → `pressOneKey(Return)` (`803-805`).

`set_value` (`394-495`): secure(meta) → deny → destructive → revalidate (`402-407`); AX set for bool-checkbox/number/string (`414-426`); string path verifies after **30 ms** (`421-422`) but `verified` is advisory only — a mismatched readback does not fall through. On AX-set error with a string value: focus → (background) AX select-all+`AXSelectedText` insert, 30 ms verify (`434-449`, `via=ax-select-insert`) → `withKeyWindow{Cmd+A; typeKeysStamped}`, 30 ms verify (`451-457`) → (only if `activate:true`) activate+Cmd+A+`typeUnicode`, **80 ms** verify, hard-fail on mismatch (`460-471`); else `ACTION_UNSUPPORTED` (`472-476`). Caps: 200,000 chars (`398`). `submit` uses AXConfirm if `via==ax` and available, else `pressOneKey` (`485-493` approx — `submit` block after `481`).

`select_text` (`501-535`): AX range set if `start` given (`510-525`), else focus + `withKeyWindow{Cmd+A}` (`528-530`); no readback verification at all [CONFIRMED — no sleep/poll in handler].

### 3.5 close_window tiers — see §5a (it is the weakness centrepiece).

---

## 4. Safety gates

### 4.1 Deny-list [CONFIRMED]

- Default prefixes (`Safety.swift:8-15`): `com.apple.systempreferences`, `com.apple.keychainaccess`, `com.agilebits.onepassword`, `com.bitwarden.`, `com.dashlane.`, `com.apple.passwords`. Case-insensitive prefix match (`44-47`).
- Extension file `~/.config/coreuse/deny.txt` (one prefix/line, `#` comments), appended to defaults (`26-38`); **1 s stat-throttle + mtime cache** (`23-42`) — a deny.txt edit can be invisible for up to ~1 s of wall time after the last stat, then picked up on mtime change.
- Enforcement primitive `denyCheck` (`Actions.swift:19-33`): bundle from meta else `bundleOfPid`; if unresolvable, **100 ms sleep + one retry** (`22-25`); still nil → fail-closed `SAFETY_DENIED_APP` **unless** `allow_denied_app:true`, in which case it passes open (`26-31`); otherwise `Safety.checkNotDenied(bundle, allowOverride:)` (`32` → `Safety.swift:49-55`).
- Override semantics: per-call `allow_denied_app:true` bypasses *only* the deny-list — not secure-field (`Safety.swift:63-65` env `COREUSE_ALLOW_SECURE_FIELD_INPUT=1` is a separate, operator-level opt-in), not confirm gates. Every call is audit-logged with `allow_denied_app`/`confirm` booleans (`Safety.swift:124-125`; written `MCPServer.swift:67,83,88`, per-step `Tools.swift:489,499`).

### 4.2 Observation vs mutation split after launch-gate removal [CONFIRMED]

- **Launch is NOT gated.** `AppLifecycle.swift:223-228`: comment says launching denied apps is "observation-adjacent"; `resolvedBid` is computed then `_ = allowDenied // retained for call compatibility; launch itself is not gated`. (README:123-124 states the same policy.)
- **No denyCheck anywhere in**: `list_apps` (`Tools.swift:135`), `list_displays` (136), `get_app_state` (327-340), `screenshot` (386-428 — including `app:` window-of-denied-app captures, `404-406`), `zoom` (430-451, screen-rect, no app concept), `check_permissions`, `launch_app`, `wait`, `run_steps` itself (per-step inherited).
- **denyCheck present in every mutating handler**: `activate_app` (`Tools.swift:237`), click element `185` / coords `255`, hover `278/292`, drag `342`, scroll `361+384`, set_value `405`, select_text `507`, close_window `548`, type_text `745/751/761`, press_key seq `1012` / single `1088`.
- **Not centralised** [CONFIRMED]: `dispatchTool` (`Tools.swift:132-157`) has no gate; `MCPServer.callTool` (`60-93`) only audits + clears cache. Enforcement is per-handler convention — a future handler that forgets `denyCheck` is ungated by construction.
- `mutatingTools` (`Models.swift:123-125`) exists only for cache invalidation, not gating — and it *includes* `launch_app`/`activate_app`, which have opposite gate treatment.

### 4.3 Match-resolved targets [CONFIRMED]

Handlers call `resolveTarget` **first**, then `denyCheck(pid: meta.pid, meta:)` on the resolved meta (click `184-185`, hover `277-278`, scroll `360-361`, set_value `405`, select_text `507`, type_text `741-745`). So a `match` (or stale-id element) resolving into a denied app **is** blocked before any mutation — but only after a full forced snapshot of that denied app has been taken and paid for (observation is allowed, so this is a cost, not a leak, by design). Meta bundle id originates from the snapshot's app (`AXClient.swift:365-367`), not from fresh pid lookup, when present.

Gaps [CONFIRMED in code]:
- **drag destination is not deny-checked**: only `fromMeta` pid (`Actions.swift:341-342`); `to_match` resolution (`332-337`) can target any app resolvable from the same args without a second check. In practice `to_match` uses the same app args as the from-side, so exploitability is narrow [INFERRED].
- Coordinate actions check the *delivery pid* (`workingPid`), and delivery is `postToPid(pid)` + window-stamp filtered by owner pid (`Background.swift:60-69`), so pixels over a denied app's overlapping window still route to the checked pid [INFERRED low-risk].
- `screenshot`/`zoom` impose no deny gate: a denied app's window can be pixels-read (and AX `get_app_state` reveals titles/values, secure fields redacted `AXClient.swift:308-310`). This follows the stated observation policy, but note the tension for password managers: redaction exists in AX text, not in screenshots [CONFIRMED code fact; policy judgement INFERRED].
- Confirm gates are not uniform: destructive-title regex (`Safety.swift:57-59,72-77`) is enforced in click/set_value/pressOneKey-AXConfirm; destructive *chord* (cmd+q) in press_key. Drag-to-trash, scroll, hover, select_text have no confirm concept [CONFIRMED — handlers contain no `requireConfirmIfDestructive` call].

### 4.4 Other gates [CONFIRMED]

- Secure fields: meta-role check (`Models.swift:109,132-137`), three type_text checks (`744,753-755,771-773`), set_value (`402-404`), press_key text-producing keys into focused secure field (`879-883`). Override is env-only, values never logged (audit logs lengths: `Safety.swift:89-103`).
- Audit: `~/.local/share/coreuse/audit.jsonl`, dir 0700/file 0600, epoch-ms ts, `seekToEnd` on every record (`108-145`); write failures swallowed (`try?`, `143-144`).

---

## 5. Known weaknesses hunt

### 5a. Stickies-class close resistance — `close_window` tier by tier [CONFIRMED mechanics]

`handleCloseWindow` `Actions.swift:539-718`. Pre-scan: serial BFS of the window subtree, depth<10, **no node cap, no deadline** (`580-609`): per `AXButton` node up to 3 AX reads (role/subrole/desc-or-frame). Candidates ordered: subrole `AXCloseButton` (`593`) → description contains "close" (`595-596`) → traffic-light geometry (within 28 pt of window origin, ≤32 pt, sorted by x+y, top 4) (`597-601,610-613`).

Verification primitive `closeOutcome()` (`565-580`): **one** fixed 200 ms sleep (`566`), then fetch windows once: `gone` if count shrank (`568`) or target title+origin (±2 px) vanished (`570-574`); `dialog` if any *new* window signature (`title|intOrigin`, `559-564`) appeared (`577-578`); else `stillPending`.

| Tier | Mechanism | Evidence |
|---|---|---|
| 1 | `AXClose` on window element, inside one `withKeyWindow` session | `619-630` |
| 1b | Menu scan (depth≤4) for title `Close Window`/`Close`/`close …`, AXPress it | `632-650` |
| 1c | AXPress each close-button candidate in order; `stillPending` → `continue` to next candidate, each +200 ms check | `652-661` |
| 2 | Stamped mouse click on **first candidate only** centre | `662-673` |
| 3 | Opt-in only (`activate:true && !strict_background`): transiently activate target (200 ms poll), retry `AXClose`, else AXPress **first candidate only**; restore prev (120 ms poll); report `activated_transiently` | `675-705` |
| — | All tiers `stillPending` → `ACTION_UNSUPPORTED` "presses were ignored even in a key-window session" | `706-710` |

Where it spins / fails for Stickies-class windows (floating utility/panel windows):

- **[CONFIRMED] Single 200 ms check per attempt, no re-poll.** A close that takes >200 ms to materialise (slow app, save-prompt sheet animation) is classified `stillPending` and the handler escalates through every remaining tier — burning `N×200 ms` + full window-list fetches — then may throw `ACTION_UNSUPPORTED` even though the window closes a moment later (false negative). Conversely the total worst-case latency with several candidates is unbounded by any overall deadline (only the per-attempt 200 ms + AX timeouts bound it). [INFERRED: this is the most likely Stickies failure shape — Stickies notes are long-lived floating panels whose close is app-mediated.]
- **[CONFIRMED] No cmd+w stamped-key tier exists in close_window** (no `pressKey` call in `539-718`). Tier 3 retries the *same* AX mechanisms that already failed in background, just with activation; it does not add the key-event mechanism that `press_key` proves works in background (`902-914`). For an app that ignores background AXClose/button presses but honours key events in a key window, all tiers fail by construction.
- **[CONFIRMED] Tier 3 gating defects**: (i) prev-frontmost via `NSWorkspace.shared.frontmostApplication` (`680`) — the very API the codebase elsewhere calls stale in this runloop-less process (`Background.swift:24-28`) and avoids via `AXFrontmost`; if stale-equals-target, tier 3 is silently skipped, and if `frontmostApplication` is nil the `let prev` fails and tier 3 is skipped too. (ii) Tier 3 retries neither the menu item nor the mouse click, and only `attempts.first` (`693`) — if the first candidate is a wrong "close"-described button, tier 3 cannot recover. (iii) `activated_transiently` restore is best-effort `prev.activate()` + 120 ms poll (`702-703`), no verification-of-restore in the result.
- **[CONFIRMED] `dialog` false positives**: any new signature (an unrelated autosave panel, a second Stickies note appearing) stops escalation and returns `closed:false, dialog_pending:true` (`668-669,711-714`) — success-shaped but nothing closed. `gone` false positives: count-shrink (`568`) credits *any* window closing; moved/resized target (>2 px) reads as `gone` (`571-573`).
- **[CONFIRMED] Wrong-window key risk in `withKeyWindow`**: the session keys `focusedWindowID(pid)` = AX focused window else first window (`Background.swift:47-57`). In multi-note Stickies the AXClose/button presses target the right element, but the **mouse-click tier** uses the explicit target window id (`665`) while tier-1 AX presses rely on app-side handling — [INFERRED] a panel that only honours close when *its* window is key/first may ignore all background tiers, and tier 3 (needs opt-in `activate:true`, which most callers won't pass) is the only escape.

### 5b. Window-creating chords (cmd+n/o/t) briefly fronting the app [CONFIRMED]

Which tier activates and why: delivery is the **stamped-events tier** (§3.3 tier 3), because stamped posting essentially always succeeds when a focused window id exists (`EventPoster.swift:88-111`); the menu fallback (§3.3 tier 4) is reached only when `focusedWindowID==0`. The key event lands in the target's key window inside a `withKeyWindow` session; AppKit then creates/orders the new window and **asynchronously activates the target app** — code comment: "observed 0.3-4s after the key event under load" (`Actions.swift:924-928`).

Detection/restore machinery (`929-987`), only when `frontBefore∉{0,pid}`, cmd held, vk∈{45=n,31=o,17=t,13=w} (`930`; vk map `KeyCodes.swift:8-9`, w=13):
- `creatingChord` (n/o/t only, **not w**) pre-counts AX windows *before* the press (`867-868`) — an extra windows fetch paid for every cmd+n/o/t press even when the target is already frontmost (guard at `929` runs later).
- Poll every **50 ms** (`938`): if `isFront(pid)` → activate prev (120 ms poll) → return `via+front-restored` (`939-944,952`).
- Deadline: **6.0 s** for creating chords, **1.5 s** for cmd+w (`935`). Early exit for creating chords: once window count increases, exit if no steal within a further **0.5 s** (`945-950`).
- If the poll expires unrestored on a creating chord: arm a detached thread (`967-984`) that sleeps **8.0 s**, and if the target is *then* frontmost, restore via `/usr/bin/osascript -e 'tell application "<name>" to activate'` (name-interpolated, `975-980`; comment explains NSWorkspace.activate is unreliable off-main-thread here, `959-963`), else `AppLifecycle.activate` (`981`). Returns `via+late-restore-armed` immediately (`985`) — caller is told "armed", not "restored".
- Brief-fronting windows are therefore structural [CONFIRMED from code + its own comments]: (i) steal-to-restore latency ≥ poll interval + activation poll (~50–170 ms best case, up to the full early-exit grace if the steal lands just after window-count increase); (ii) steals landing between the 0.5 s post-increase grace and the 8 s late check front the app for **seconds**; (iii) steals landing *after* the single 8 s check are never restored (comment `968-970` accepts this trade-off); (iv) conversely, a *deliberate* user switch to the target within 8 s gets stolen back, because the late check only tests `isFront(target)`, not who fronted it (`973`).
- Cost: a cmd+n that creates its window promptly still blocks until increase+0.5 s (≈0.5 s+); one whose window never appears blocks the full **6 s** poll. In `keys:[...]` sequences this repeats per entry (§3.3).

### 5c. Fixed sleeps / polls on hot paths (complete inventory) [CONFIRMED]

| Where | Sleep/poll | File:line |
|---|---|---|
| Every mouse/scroll event post | 12 ms after post | `EventPoster.swift:26` |
| Click (per click count) | 80 ms | `EventPoster.swift:58` |
| Drag steps | 10 × 16 ms (+12 ms/post) | `EventPoster.swift:70` |
| pressKey fallback paths | 3 ms | `EventPoster.swift:117,124` |
| typeKeysStamped / typeUnicode | 2 ms/char; 2 ms/20 UTF-16 units | `EventPoster.swift:144,169` |
| `withKeyWindow` (most event actions) | 5 ms + SkyLight records | `Background.swift:143` |
| denyCheck unresolvable bundle | 100 ms ×1 retry | `Actions.swift:23` |
| Toggle readback (events click) | 80 ms | `Actions.swift:237` |
| set_value verifies | 30 ms (×3 paths), 80 ms activate path | `Actions.swift:421,447,456,465` |
| tryAXInsert verify | 30 ms | `Actions.swift:1000` |
| pollValueLanded (type_text key-window) | 8 × 100 ms = ≤800 ms | `Actions.swift:51-59,797` |
| closeOutcome (per attempt) | 200 ms × attempts | `Actions.swift:566` |
| pressOneKey front-restore poll | 50 ms interval, 6.0 s / 1.5 s deadlines; +8 s late thread | `Actions.swift:935,938,972` |
| appendReturnState settle | 80 ms default (≤2000) + 2×250 ms state_query retries | `Tools.swift:361-362,376` |
| AppLifecycle.resolve retry | 25 ms × ≤1.5 s | `AppLifecycle.swift:85` |
| activate poll | 20 ms × waitMs (120–250 ms typical) | `AppLifecycle.swift:144` |
| waitForFirstWindow / launch poll | 25 ms × ≤3 s / ≤wait | `AppLifecycle.swift:164,278` |
| Deny-list stat throttle | 1 s cache | `Safety.swift:24` |
| Menu-shortcut cache | 60 s TTL | `Actions.swift:837` |
| Snapshot cache | 4 s TTL | `Tools.swift:264` |
| SCShareableContent cache | 2 s TTL; 15 s semaphore timeouts | `Screenshotter.swift:16,25,46` |
| `wait` tool | explicit, ≤30 s | `Tools.swift:460` |

No `usleep`/busy-wait; all are `Thread.sleep` or deadline polls. The single-threaded stdio loop (§0) means every one of these sleeps blocks the next tool call.

---

## 6. Ranked improvement opportunities

Class = evidence class of the *underlying defect*. Effect/risk are [INFERRED] judgements.

| # | Improvement (file:line) | Class | Expected effect | Risk |
|---|---|---|---|---|
| I-1 | **Poll `closeOutcome` instead of one 200 ms check**: loop 25–50 ms up to ~1.5 s, early-exit on gone/dialog (`Actions.swift:565-580`). | CONFIRMED defect | Eliminates false `stillPending`→escalation and false `ACTION_UNSUPPORTED` for slow closes (Stickies-class); typical fast closes still return in ~50–200 ms. | Low. Worst case (never closes) grows from 200 ms to cap per tier — bound total by an overall close deadline. |
| I-2 | **Don't clear the just-taken return_state/match snapshot**: cache-clear runs *after* dispatch (`MCPServer.swift:68`) and wipes the forced snapshot `appendReturnState` just stored (`Tools.swift:320-323,363`). Move clear to before dispatch, or exempt entries created during the call. | CONFIRMED waste | Next `get_app_state` (the verification step in the standard loop) becomes a 4 s-cache hit instead of a full re-walk — likely the largest single latency saving available. | Low–medium: must still invalidate the *pre-action* entry before acting; generation-pinning (`263`) already guards staleness across snapshots. |
| I-3 | **Add a stamped cmd+w tier to close_window** before tier 3, gated on focused-window == target window (`Actions.swift:616-673` region; machinery exists `EventPoster.pressKeyStamped`). | CONFIRMED absence | New mechanism diversity for apps ignoring background AXClose/buttons (Stickies-class hypothesis, §5a) without needing `activate:true`. | Medium: cmd+w acts on the *key* window — wrong-window close if key≠target; mitigate with `Background.focusedWindowID` equality check first. |
| I-4 | **Fix tier-3 identity + coverage**: use `Background.frontmostPid()` (AXFrontmost) not `NSWorkspace.frontmostApplication` (`Actions.swift:680` vs `Background.swift:29-35`); retry menu + mouse + all candidates, not `attempts.first` (`693`). | CONFIRMED defect | Tier 3 fires when intended and actually tries the full ladder frontmost. | Low: more activation churn when tier 3 runs; stays opt-in. |
| I-5 | **Creating-chord poll: backoff + cheaper count**: poll `isFront` at 50 ms but check window-count via one CGWindowList snapshot (owner-pid count) instead of AX windows IPC every 50 ms (`Actions.swift:938,945-947`); skip the pre-count when target already frontmost (move `867-868` behind an `isFront` check). | CONFIRMED waste | Up to ~120 AX IPCs saved per cmd+n; 6 s worst-case poll gets cheaper. Steal visibility unchanged. | Low. CG count vs AX count semantics differ slightly (offscreen windows) — early-exit timing shifts, restore correctness unaffected. |
| I-6 | **return_state settle → conditional**: snapshot first; only if `state_query` unmatched (or a cheap AX "busy" probe?) sleep+resnapshot. Today 80 ms is unconditional (`Tools.swift:361-363`) and `run_steps` proves 0 ms settle is shippable (`520`). | CONFIRMED waste | −80 ms on every `return_state` call (the common verification path). | Medium: plain `return_state` without query may capture pre-reaction UI; generation stamps already tell callers to re-snapshot. Compromise: keep a small (20–30 ms) floor. |
| I-7 | **Toggle/set-value/AX-insert verifies: short polls instead of single sleeps**: AXPress toggle readback is immediate (`Actions.swift:208-217`) vs 80 ms on events path (`237`); set_value string verify single 30 ms (`421`); tryAXInsert single 30 ms (`1000`). Poll 10 ms × ≤8 (pattern exists: `pollValueLanded 51-59`). | CONFIRMED asymmetry | Fewer false `TOGGLE_UNCHANGED`/fallback-to-key-window escalations (each fallback costs the 800 ms poll). | Low: bounded added latency only on slow fields. |
| I-8 | **Centralise deny gating in dispatch** for the `mutatingTools` set (resolve bundle once, check in `MCPServer.callTool`/`dispatchTool` `MCPServer.swift:60-68`), keeping per-handler meta checks for match-resolved targets. Also deny-check drag's `to_match` target (`Actions.swift:332-342`). | CONFIRMED gap (per-handler convention, §4.2–4.3) | Future/ forgotten handlers can't silently become ungated; drag destination covered. | Medium: double bundle lookups (100 ms fail-closed retry path `Actions.swift:22-25`) on hot paths; classification of observation tools must stay exact or `launch_app` regresses (§4.2). |
| I-9 | **Launch: drop nested redundant first-window wait / surface timeout**: `waitForFirstWindow` returns Void (`AppLifecycle.swift:151-166`) and is called inside the poll loop (`266,271`) — a windowless app burns 3 s then succeeds anyway. Return Bool; in-loop call with remaining-deadline budget; surface `window_seen` in result; also surface `alreadyRunning` (`236` dropped at `Tools.swift:230-232`). | CONFIRMED waste/drop | Windowless/accessory launches return up to 3 s sooner; callers can tell ready-vs-started. | Low: callers relying on "returned ⇒ window exists" (none in-tree) would need the new field. |
| I-10 | **Bound close_window pre-scan**: BFS depth 10 has no cap/deadline (`Actions.swift:580-609`, serial ≤3 AX reads/node). Reuse walk budgets (`scanCap`/`walkTimeout`, `AXClient.swift:200,256`). | CONFIRMED unbounded | Worst-case close latency becomes predictable on huge trees. | Low: a close button beyond cap would be missed (depth 10 already bounds). |
| I-11 | **Menu-cache eviction only on failure**: evicted after every menu attempt incl. success (`Actions.swift:919`), defeating the 60 s TTL (`837`). | CONFIRMED waste | Repeated cmd-shortcut menu fallbacks become cache hits (~200 AX calls saved per cold scan). | Very low. |
| I-12 | **Late-restore hardening**: quote/escape app name in osascript string (`Actions.swift:977`) or use bundle-id form where it works; re-check `frontBefore` stability (only restore if frontmost is still the target *and* no user activation intervened — e.g. record target's activation counter if available). | CONFIRMED interpolation; INFERRED misfire | Fewer silent late-restore failures for oddly-named apps; fewer stolen-back deliberate switches. | Low. (User-switch detection has no clean API in a runloop-less process — may be infeasible; document instead.) |
| I-13 | **Policy decision (not a bug fix)**: `screenshot` of a denied app's window is ungated (`Tools.swift:404-406`) while AX text redacts secure fields. Decide explicitly whether pixel observation of deny-listed apps is intended; if not, add pid denyCheck to the `app:` capture branch only (display/zoom remain observation). | CONFIRMED asymmetry | Closes the password-manager pixel-read path if policy says so. | Medium product risk: breaks read-only Settings flows that motivated the launch-gate removal (`AppLifecycle.swift:223-228`). |

### Explicitly INFERRED (no code defect proven, flagged for live verification)

- Stickies specifically ignoring background `AXClose` (packages as panels; `focusedWindowID` may key the wrong note) — §5a mechanism is CONFIRMED, the Stickies attribution is INFERRED and should be verified live on the Mini with `COREUSE_TIMING=1` (`Actions.swift:871-875`) + `via` values in results.
- Warm-snapshot waste on non-default first snapshots (§1.4) and generation-expiry side effect of `launch_app` on other apps' ids — INFERRED from `Tools.swift:226-228` + `Models.swift:151-157`.
- Coordinate-action overlap risk (§4.3) — INFERRED low, given pid-posting + owner-filtered stamping.

## 7. One-paragraph summary

coreuse is a background-first, AX-first MCP server whose speed comes from three bets: return at first CG window on launch (`AppLifecycle.swift:262-272`), a 4 s generation-pinned snapshot cache with parallel BFS walks (`Tools.swift:262-264`, `AXClient.swift:287-336`), and SkyLight focus-without-raise key-window sessions (`Background.swift:137-146`) that let stamped events and AXPress land without stealing frontmost. Its weaknesses are the mirror image: no AX observers anywhere, so settle, verification and close-detection are fixed sleeps and polls (200 ms close checks, 800 ms typing readback, 80 ms return_state settle, 6 s + 8 s front-restore machinery for cmd+n); per-handler (non-central) safety checks with a deliberately ungated launch/observation layer; and a close_window ladder whose tiers mostly retry the same AX mechanisms. The highest-leverage fixes are polling closeOutcome (I-1), preserving the return_state snapshot cache (I-2), and adding a stamped cmd+w tier (I-3).
