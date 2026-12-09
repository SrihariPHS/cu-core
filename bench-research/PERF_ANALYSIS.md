# coreuse vs munim-computer-use — performance analysis (read-only)

Date: 2026-12-09. Scope: static, read-only analysis of `coreuse` (1911 lines Swift,
`/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse/Sources/Coreuse/`)
against the documented incumbent behaviour in
[REVERSE_MUNIM.md](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/munim/REVERSE_MUNIM.md)
and `munim-tools.json`. No GUI app or MCP computer-use tool was driven for this
analysis (the main agent is benchmarking the shared desktop serially); no live
timings were taken. All coreuse facts are **[src]** with file:line; munim facts are
**[doc]** (tool descriptions/signatures); wall-time/token figures are **estimates**
from the stated formulas, i.e. sensitivity models, not measurements.

## 0. Executive picture

coreuse's costs are dominated by one decision: **the default `get_app_state` walk
fetches ~13 AX IPCs per visited node for every node, returns every walked node as a
verbose JSON object, and applies `query`/`interactive_only` only as a post-walk
filter against a walk budget that has already truncated BFS.** Munim's documented
model is the inverse on all three axes: interactive-only outline output, `query`
searches *past* the emit cap (cap = max matches), and `return_state` waits ≤2 s for
the app to react before re-snapshotting **[doc]**.

Everything is serialised through a single-threaded stdio loop
(`main.swift:5-10`: `readLine` → `MCPServer.handle` → write), so every AX timeout,
sleep, and poll below blocks all other tools. There is no walk deadline, no AX
result caching, and no `AXObserver`-style invalidation (munim's binary shows an
`AXEventMonitor`/`OutlineWalk` pair **[bin]** in REVERSE_MUNIM §3/§10; coreuse
re-walks from scratch on every snapshot).

### Per-operation cost inventory (coreuse, from source)

| Operation | AX IPCs / calls | Sleeps / polls | Output size (est.) |
|---|---|---|---|
| `get_app_state` default | ~13/node × 1000-node budget ≈ **13,000 IPCs** (65k at `max_elements=5000`) | none, but no total deadline; each IPC allowed 2.0 s timeout | 1000 records ≈ 150–330 KB JSON (see §1.3) |
| `get_app_state` + `query` / `interactive_only` | **identical walk**; filter is post-walk (`Tools.swift:239-256`) | none | smaller only in returned records; walk cost unchanged |
| Action + `return_state` | action (~2–5 calls) **+ full second walk** (~13k IPCs at default 1000) | **0 ms settle** (`Tools.swift:282-291`) vs munim ≤2 s | action result + another ~150–330 KB snapshot |
| `list_apps` (≤40 apps) | per app: `AXWindows` (1) + up to 2/window (`kAXMain`+title) ≈ 3–7/app → **120–280 IPCs serial** | each call up to 2 s timeout on a hung app | small |
| `launch_app` | `AXWindows` per 100 ms poll; `Bundle(url:)` plist re-read per poll iteration in one path | semaphore up to `wait+5 s`, then pid poll 100 ms, then window poll 100 ms capped at 3 s | small |
| `screenshot` | 2 serial ScreenCaptureKit round-trips, **15 s timeout each** (30 s worst) | `DispatchSemaphore.wait` blocks the loop | PNG default, longest side 1920 px, then base64 (+33%) |
| `screenshot` jpeg | as above **+ full PNG encode + decode** inside `downscale()` before JPEG encode | — | redundant encode path (§6) |
| `click` (events fallback) | `AX.frame` 2 + role check 1 (+AXPress path: 1 perform) | `EventPoster`: 12 ms/event + 80 ms/click ≈ **116 ms floor** | small (+ snapshot if `return_state`) |
| `type_text` | focus set 1, secure-check 1 | activate poll up to 150 ms/20 ms steps + 12 ms per post; 20-char chunks ⇒ **1.2 s sleep per 1000 chars** | small (+ snapshot if `return_state`) |
| `drag` | 2× frame/lookup | 10 steps × (12+16) ms ≈ **316 ms floor** | small |
| every tool call | — | audit: ISO8601 formatter alloc + `createDirectory` + open/write/close file per call (`Safety.swift:87-116`); deny-list re-reads `deny.txt` per mutating call (`Safety.swift:17-28`) | — |

## 1. The walk: `AXWalk.walk` (`AXClient.swift:149-226`)

### 1.1 Thirteen IPCs per node, unconditional

For every visited element the walk issues, in order (`AXClient.swift:187-219`):

1. `AXRole` 2. `AXSubrole` 3. `AXTitle` 4. `AXDescription` 5. `AXValue`
6. `AXUIElementCopyActionNames` (own IPC, `AXClient.swift:76-87`)
7. `AXPosition` + 8. `AXSize` (via `AX.frame`, `:52-55`)
9. `AXHelp` 10. `AXIdentifier` 11. `AXEnabled` 12. `AXFocused`
13. `AXChildren` (`:219`; +1 more `AXChildrenInNavigationOrder` for empty
children at depth < 2, `:71-73`)

Plus a window pre-pass (`:162-170`: title+frame+main ≈ 4 IPCs/window) whose
results are then **re-fetched** when the window itself is walked.

Consequences:

- **No role-conditional fetching.** `AXValue` is fetched for `AXGroup`/`AXStaticText`/
  `AXWebArea` nodes too (potentially the element's whole text payload over IPC, then
  locally truncated to 300 chars at `:192` / `Models.swift:85-88` — the transport
  cost is already paid). `AXHelp` and `AXIdentifier` are fetched for all 1000 nodes
  although they are almost never the deciding attribute. `actionNames()` is fetched
  for all nodes although actions are only consumed for the single element a later
  `click` targets (`Actions.swift:52-54` reads `meta.actions`).
- **Dead-node waste.** `AX.copyAttr` discards the `AXError` (`AXClient.swift:14-19`);
  if the role fetch times out/errs, the walk still tries the other 11 attributes on
  that element, each allowed its own 2.0 s messaging timeout (`:8-12`, set per
  element at `:159`). One wedged WebKit AX subtree can burn 11 × 2 s per node.
- **No total deadline.** Worst case is unbounded in practice: 13k calls × 2 s is
  theoretical, but even a 1 %-timeout rate on a busy app adds ~260 s of stalls.
  Sensitivity model for the default 1000-node walk (13k IPCs):

  | per-IPC cost | 13/node (today) | 4/node (slim, §8 #3) |
  |---|---|---|
  | 0.1 ms (idle native app) | 1.3 s | 0.4 s |
  | 0.3 ms | 3.9 s | 1.2 s |
  | 1.0 ms (busy Safari/WebKit bridge, first-touch AX tree build) | 13 s | 4 s |

  At `max_elements=5000` multiply by 5 (65k IPCs; 6.5–65 s in the same model).
  These are models, but the *ratio* is structural: cost is linear in IPC count and
  coreuse issues 3–4× the IPCs a role-conditional walk needs.

### 1.2 BFS order + all-windows roots starve deep/main-window content

Queue seeded with **all windows** (`AXClient.swift:156-173`), then strict
level-order. Two costs:

- **Interleaving:** with N windows, breadth from every window is visited before
  depth in any one. The window the agent cares about (usually main/largest) may
  contribute only ~1000/N of the budget before truncation.
- **Level-order vs document order:** a target button at depth 12 is visited only
  after *every* node at depth ≤11. In a Safari page (deeply nested divs under
  `AXWebArea`), that is thousands of layout/static nodes before the first deep
  control. A DFS pre-order (document order) reaches page-ordered controls
  proportionally to their position in the page. Munim's outline is an indented
  (pre-order) listing **[doc]**, and its `query` "searches the whole outline"
  **[doc, munim-tools.json `get_app_state` signature]** — consistent with a
  document-order scan.

### 1.3 Output size: JSON objects vs interactive outline

`ElementRecord.toObject()` (`AXClient.swift:125-139`) emits per element: id,
parent_id, depth, role, subrole, title, description, value, help, identifier,
enabled, focused, a nested `frame{x,y,w,h}` object, and an `actions` array.
Modelled serialised sizes (python `json.dumps(..., sort_keys=True)`, same
`.sortedKeys` as `Models.swift:51`):

- rich interactive record (title+desc+value+help+identifier+frame+2 actions): **343 B**
- typical static-text record: **213 B**; bare layout group: **78 B**

Blended Safari-like tree ≈ 150–250 B/element ⇒ **150–250 KB per default snapshot,
0.75–1.25 MB at 5000**, i.e. very roughly 40k–80k LLM tokens per snapshot at
~4 chars/token (JSON keys repeat per record, so token density is worse than prose).
Munim emits one indented line per *interactive* element (`[e12] AXButton "…"`,
(~37 B modelled) — for 200 interactive controls ≈ 7 KB / ~2k tokens, **~10–30×
smaller**. Even if munim's walk internally traverses as much, its *returned*
payload and therefore LLM ingestion latency/context pressure is an order of
magnitude smaller. coreuse's payload is appended again wholesale on every
`return_state` (§4).

### 1.4 Depth cutoff is silent

`max_depth` default 14 (vs munim 18 **[doc]**). Children beyond depth are simply
not enqueued (`AXClient.swift:218`); `truncated` only reflects the element budget
(`:178-182`). A small-but-deep tree (Xcode/Safari settings panes, nested Electron
groups) can return `truncated:false` while omitting every control below depth 14.
The agent's only remedy is a second, more expensive call guessing larger
`max_depth`/`max_elements`.

## 2. Query/interactive correctness under budget truncation — the worst bug-shaped cost

`snapshotObject` (`Tools.swift:224-272`) walks first (budget = `max_elements`,
default 1000, `Tools.swift:225`), *then* filters:

```swift
let visible = walk.records.filter { !$0.pruned }
... seeds = visible matching query / interactiveRoles ...
keep = seeds + ancestors; outRecords = visible.filter { keepIds.contains($0.id) }
```

Munim semantics **[doc, munim-tools.json]**: *"It searches the whole outline, not
just the first max_elements elements… With `query`, [max_elements is] the maximum
matches to list instead: a query searches past this cap. Prefer `query` over
raising this."*

coreuse inverts this. Concretely, for a Safari page where the target button sits
at BFS position ~2400:

1. `get_app_state(app:"Safari", query:"Checkout")` walks 1000 nodes (~13k IPCs),
   finds nothing, returns `returned_count:0, truncated:true,
   dropped_queued:<queue remainder>` — a **false negative** that looks like
   "not on this page".
2. The agent retries with `max_elements:5000`: ~65k IPCs and a multi-hundred-KB
   response filtered down to a handful of matches (the expensive way to ask a
   cheap question), or retries with a different query string (repeating the
   identical 1000-node walk each time — no caching).
3. There is **no resume/offset**: `dropped_queued` is an honest counter but
   unactionable; elements past the budget are unreachable except by raising the
   budget (5× cost) or guessing the right query *and* hoping BFS order cooperates.

Secondary correctness notes in the same path:

- Query matching runs over already-truncated strings (title/desc/value capped at
  300 chars in the walk, `AXClient.swift:192-199`), so a match past char 300 of a
  long value is missed even when the element *was* walked. The full string was
  already transferred over IPC; matching before truncation is free.
- With `prune_layout`, ancestors that were pruned break the ancestor chain
  (`byId` is built from `visible` only, `Tools.swift:240`), so retained matches
  can lose their path context.
- `dropped` counts only queued-but-unvisited nodes (`AXClient.swift:180`), not
  their unexpanded subtrees — the true tree size is unknowable from the response.

`interactive_only` has the identical flaw: the budget is spent on `AXGroup`/
`AXStaticText`/`AXWebArea` layout scaffolding before reaching controls deep in
the tree, instead of the budget counting *matches* as munim does.

## 3. Default snapshot on huge trees (Safari) — combined effect

Default `get_app_state` = 1000 visited nodes, depth 14, `prune_layout=false`,
`interactive_only=false` (`Tools.swift:225-238`). For Safari specifically:

- WebKit builds its AX tree lazily; first `AXChildren` on `AXWebArea` can cost
  far more than a native-app IPC. The 2 s/attribute timeout then applies per
  attribute, per node (§1.1).
- Of the first 1000 BFS nodes, a large share is page scaffolding/static text;
  interactive controls (toolbar + page links/buttons) are a minority, and deep
  page controls may not be reached at all (§1.2, §2).
- The response is ~150–250 KB of JSON for what munim returns as a few hundred
  interactive lines (§1.3). The agent pays this on *every* snapshot and again on
  every `return_state`.
- Elements behind a modal sheet/popover are not scoped out (munim scopes the
  outline to the blocking dialog's controls **[doc]**); coreuse spends budget on
  content the user cannot interact with.
- Offscreen rows (long pages/lists) are walked and returned (munim skips
  offscreen rows unless `offscreen:true` **[doc]**); coreuse even pays 2 IPCs per
  node for `AXPosition`/`AXSize` and then doesn't use the frame to skip anything
  in the walk.

Net: on Safari, default coreuse snapshot is simultaneously the most expensive
option (IPC count), the largest payload, and the least likely to contain the
deeper target — prompting the expensive `max_elements:5000` retry (§2).

## 4. `return_state` (`Tools.swift:282-291`, callers in `Actions.swift`)

```swift
guard a.bool("return_state") else { return }
... snapshotObject(session:app:a:["max_elements": a["max_elements"] ?? 1000, ...])
```

- **No settle wait at all.** Munim: *"wait for the app to finish reacting (up to
  2 s) and append a fresh get_app_state"* **[doc]**. coreuse snapshots
  immediately. The EventPoster sleeps accidently provide ~12–116 ms, far short of
  menu-open/navigation/animation timescales (~300 ms–2 s). Typical failure: click
  a button that opens a menu/navigates → returned state shows the *pre-action*
  UI → agent must `wait` + `get_app_state` again = **+1–2 tool calls**, erasing
  the latency "saving" (the saved ≤2 s is repaid as a full extra walk + an LLM
  round-trip, which dwarfs it). The toggle check in `handleClick`
  (`Actions.swift:58-67`) likewise reads back instantly and can spuriously throw
  `TOGGLE_UNCHANGED` for asynchronously-updated checkboxes.
- **Full-price snapshot.** `return_state` re-walks at the action's
  `max_elements` (default 1000 ⇒ ~13k IPCs) — i.e. ≥95 % of an
  action+`return_state` call's server time is the verification snapshot, and it
  appends another ~150–250 KB JSON object (§1.3).
- **Undocumented knobs.** Action tool schemas (`Tools.swift:57-98`) do not
  declare `state_query` or `max_elements`; `appendReturnState` reads them via
  `additionalProperties:true`, but an agent following the schema will never send
  `state_query`, so the returned state is unfiltered by default. Munim documents
  `state_query` on every action **[doc]**.
- Credit where due: `run_steps` applies `return_state` once at the end
  (`Tools.swift:410-415`), correctly amortising one snapshot over ≤50 steps —
  keep that shape when adding settle (settle once, after the last step).

## 5. `list_apps` per-app AX (`AppLifecycle.swift:29-56`)

For ≤40 regular apps it performs, serially per app: `AXWindows` fetch (1 IPC),
then per window `kAXMain` (1 IPC) + title (1 IPC) until a main/first window with
a non-empty title breaks (`:46-52`). Typical ≈ 3 IPCs/app ⇒ ~120 IPCs for 40
apps. Average cost is trivial; the **tail** is the problem: every IPC carries the
2 s messaging timeout, so one hung/background app costs up to ~6 s (windows +
main + title on a dead element, cf. §1.1), and several hung apps make `list_apps`
— the documented *first* call of every task — take tens of seconds, blocking the
single-threaded loop throughout. There is also a schema cliff: with >40 apps
(`:40`), `window_count`/`main_window_title` silently vanish for *all* apps.

Munim's `list_apps` returns the same fields (pid, bundle, window count, main
window title) **[doc]**; whether it pays per-app AX is unverified [REVERSE_MUNIM
§11], but coreuse has a strictly cheaper source available: one
`CGWindowListCopyWindowInfo` call returns owner pid + window title for all
on-screen windows locally (~1–10 ms total, no per-app IPC, no timeout exposure).
AX fallback can remain for apps with no on-screen windows.

## 6. `launch_app` (`AppLifecycle.swift:118-213`, `Tools.swift:195-206`)

Layered waits, mismatched with the documented contract ("Returns when running
(default wait 10s)", `Tools.swift:39`):

1. `ws.openApplication` completion semaphore waits `max(waitSeconds,1)+5` s
   (`AppLifecycle.swift:192`) — so `wait_seconds:0` ("start and return",
   munim-style fire-and-forget **[doc]**) still blocks up to 6 s for the open
   callback, and default wait can block 15 s here alone.
2. Pid poll loop (100 ms sleeps, `:198-210`) then runs for a *fresh* `waitSeconds`
   — worst-case total ≈ 25 s against a documented 10 s. In the
   `launchedPid==0` path it re-reads `Bundle(url:)` (plist parse of the target
   app) **every 100 ms iteration** (`:203`) instead of caching the bundle id once.
3. `waitForFirstWindow` is capped at `min(waitSeconds, 3)` (`:200,205`) despite
   the 10 s budget: a slow app (first window at 4 s) returns "running" with no
   window; the agent's next `get_app_state` walks the windowless app element
   (menubar subtree, up to 1000 nodes) and likely retries — +1 wasted tool call.
   The already-running fast path (`:177-180`) skips the window wait entirely,
   inconsistently.
4. Each window poll is an AX call to a *launching* app — precisely the process
   most likely to stall — with the 2 s timeout applying per poll.

Typical fast launches are unaffected (callback + first poll hit ≈ launch time);
the costs land on slow/hung launches and on `wait_seconds:0` callers.

## 7. Screenshot encode path (`Screenshotter.swift`, `Tools.swift:295-354`)

What is right: SCK capture itself is size-capped via `SCStreamConfiguration`
(`scaledSize`, `Screenshotter.swift:69-94`) — the capture is not pulled at native
resolution for display/window shots. Problems are around it:

- **No shareable-content cache.** Every screenshot/zoom pays a fresh
  `SCShareableContent.current` enumeration (all displays/windows/apps; typically
  tens–hundreds of ms) before capture. Munim's binary shows a `DisplayCache`
  (backing scale + capture-mapping caching) **[bin, REVERSE_MUNIM §5]**.
- **Serial 15 s + 15 s timeouts** (`Screenshotter.swift:12,33`): shareable-content
  fetch and capture each block the loop up to 15 s = 30 s worst case before a
  `TIMEOUT` error, with no fallback (munim falls back to `/usr/sbin/screencapture`
  on SCK timeout/no-image **[bin]**). An agent retry doubles the stall.
- **JPEG path double-encodes.** `handleScreenshot` (`Tools.swift:313`) calls
  `downscale()` for jpeg, which unconditionally `encodePNG`s the full image,
  thumbnails from that PNG, returns it, and *then* the caller JPEG-encodes
  (`Screenshotter.swift:58-67`) — PNG-encode + decode + JPEG-encode, and the
  thumbnail is a no-op when the SCK-capped image is already ≤ `max_dimension`
  (unlike `handleZoom`, `Tools.swift:345`, which size-checks first). For a
  1920 px image the wasted PNG round-trip is plausibly 100–400 ms of the encode
  path. `captureRect` (zoom) has the same shape at native region resolution.
- **Default size/format.** coreuse defaults to PNG at longest-side 1920
  (`Tools.swift:301`); munim defaults to `max_width` 1400 **[doc]**. Pixel area
  ratio (1920/1400)² ≈ 1.9×, and PNG photo bytes scale with area, so coreuse's
  default payload (pre-base64) is roughly double munim's cap before format
  choice — paid again in base64 expansion at `MCPServer.swift:70`.
- JPEG quality default differs by path (0.55 screenshot caller `Tools.swift:314`
  vs 0.8 library default `Screenshotter.swift:54` used by zoom) — a consistency
  nit, not latency.

## 8. Ranked optimisation list

Ranking weighs (a) wall-time of the common path, (b) tool-calls saved (each extra
agent turn costs an LLM round-trip that dwarfs server ms), (c) correctness
(false negatives cause the most expensive retries). "Effect" figures use the §1.1
IPC model and §1.3 size model.

### #1 — Make `query`/`interactive_only` walk-time match budgets (munim semantics)
- **Change:** Pass the predicate into `AXWalk`. Walk with a separate *scan* budget
  (e.g. 20k cheap visits, or a time deadline) independent of the *emit* budget;
  emit/store only matches (≤ `max_elements`, default 800) plus ancestors. Prefer
  DFS pre-order for the scan so matches surface in document order and the walk can
  stop as soon as the match budget fills. Match against untruncated
  title/desc/value; truncate only for output. Report `scanned`, `matches`,
  `scan_truncated` honestly.
- **Effect:** Eliminates the §2 false-negative → `max_elements:5000` retry cycle:
  worst-case *per-call* walk grows (scan > 1000 cheap nodes), but tool-calls for
  "find element X on a big page" drop from 2–4 (fail + retry + verify) to 1, and
  success becomes deterministic instead of BFS-position-dependent. Combined with
  #3's cheap scan (~4 IPCs/node), a 20k-node scan ≈ 80k cheap IPCs worst case —
  bounded by the scan deadline in #4.
- **Risk:** Medium. Ancestor retention needs a path stack (DFS makes this natural);
  scan must be deadline-bounded or a pathological tree trades one timeout for
  another. Semantics change is *toward* munim's documented contract, so agent
  transfer improves.

### #2 — Default the outline to interactive-only (+ prune layout, offscreen-skip, dialog scope)
- **Change:** Flip defaults: `interactive_only=true`, `prune_layout=true`,
  emit cap 800; skip offscreen elements (frame outside window frame) unless
  `offscreen=true`; if a sheet/popover/dialog subtree is present, scope emission
  to it (munim behaviour **[doc]**). Keep `full`/`interactive_only=false` as the
  escape hatch. During the walk, apply #3 so non-interactive nodes cost ~4 IPCs
  and are not stored/emitted.
- **Effect:** Returned payload ~150–250 KB → ~15–75 KB JSON (or far less as text
  lines, §1.3): **5–10× less context per snapshot**, proportionally less LLM
  ingestion latency on every snapshot and every `return_state`. Fewer junk ids ⇒
  fewer wasted agent turns. AX saving only lands with #3 (post-filtering alone
  saves bytes, not IPCs — today's flaw).
- **Risk:** Medium. Tasks that need static text (alert body text, labels) regress
  if the hatch isn't obvious; mitigate by always including static text *inside
  dialogs/alerts* and keeping the explicit opt-out in the schema description.
  Dialog detection heuristics can false-positive — scope only on `AXSheet`/
  popover roles, and say so in the output (`scoped_to` field).

### #3 — Slim the walk: role-conditional attributes, lazy actions/frame/help
- **Change:** Fetch `AXRole` first; then per role fetch only what emission/action
  needs: title/desc for labelled roles, value only for text-field/slider/
  checkbox-class roles, frame+enabled+focused only for interactive roles.
  Drop `AXHelp`/`AXIdentifier` from the default walk (fetch on demand).
  **Stop fetching `actionNames()` per node** — fetch lazily in `SessionState.lookup`
  consumers (`Actions.swift` click/right-click/set_value paths) for the one
  acted-on element. Investigate `AXUIElementCopyMultipleAttributeValues` to batch
  the remaining scalar attributes into 1 IPC instead of ~6 (verify its
  partial-failure semantics on unsupported attributes first). Skip the window
  pre-pass re-fetch by reusing walked window records.
- **Effect:** ~13 → ~3–4 IPCs/node: default walk 13k → ~4k IPCs (**~3× wall-time**
  in the §1.1 model: e.g. 3.9 s → 1.2 s at 0.3 ms/IPC; 13 s → 4 s at 1 ms/IPC),
  and every `return_state` snapshot inherits the same factor. Also removes the
  11-dead-attribute waste: abort a node early when the role fetch errors.
- **Risk:** Low–medium. Output schema loses `help`/`identifier`/`actions` for
  non-interactive nodes (agents rarely act on those; acted-on elements get live
  fetches). `CopyMultipleAttributeValues` behaviour varies — gate behind the
  role-conditional path as an optimisation, not a requirement. Lazy `actionNames`
  adds 1 IPC per action (vs 1000 per snapshot) — net huge win, tiny added
  action latency (~1 IPC).

### #4 — Walk deadline + abort-on-error per element
- **Change:** Overall walk budget in wall-time (default ~3–5 s, env-tunable like
  `COREUSE_AX_TIMEOUT`); lower per-call timeout during walks (e.g. 0.25–0.5 s vs
  the global 2 s); on `AXError` from the role fetch, skip the node's remaining
  attributes (and optionally its subtree). Return partial results with
  `truncated:true` + elapsed/scan counters instead of blocking the loop.
- **Effect:** Caps p99 snapshot latency; one hung WebKit subtree no longer stalls
  the single-threaded server for tens of seconds (currently each wedged node can
  contribute up to ~26 s of sequential 2 s timeouts). Prevents client timeouts
  that force full re-walks.
- **Risk:** Low. Slow-but-valid elements may drop out on busy machines — visible
  via `truncated`/`scanned` counters (#1) so the agent can retry scoped, rather
  than hanging silently.

### #5 — `return_state`: bounded adaptive settle + filtered snapshot
- **Change:** After acting, wait for quiet: poll a cheap change signal (window
  title/`AXFocusedUIElement`/element-count fingerprint, or simply sleep-poll
  100–250 ms steps) until stable or 2 s cap (munim's bound **[doc]**, but adaptive
  — fast apps return in ~100–300 ms, not a fixed 2 s). Document `state_query` and
  a smaller default emit budget (800, interactive) in every action schema; make
  the returned snapshot obey #1/#2 by default. Apply a short poll (≤300 ms) to
  the checkbox/radio read-back in `handleClick` before declaring
  `TOGGLE_UNCHANGED`.
- **Effect:** +0.1–2 s per verified action in the worst case, but **−1 tool call**
  (the follow-up `wait`+`get_app_state`) whenever the UI updates asynchronously —
  menus, navigation, toggles — which is the common case for clicks that *do*
  something. Net wall-time per completed task step goes down despite the added
  settle; spurious toggle errors (and their retries) disappear.
- **Risk:** Low–medium. A fixed 2 s sleep would tax tight `run_steps` sequences;
  the adaptive quiet-check avoids that (and `run_steps` settles once at the end,
  `Tools.swift:410-415` — keep). "Quiet" detection on a continuously-animating app
  burns the full 2 s — acceptable, capped, and still ≤ munim.

### #6 — `list_apps` via `CGWindowListCopyWindowInfo`, AX only as fallback
- **Change:** One `CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly)`
  call grouped by owner pid for `window_count` + main-window title (largest/first
  per pid); drop the >40-apps cliff (same fields regardless of count); reserve
  per-app AX for pids with zero on-screen windows if exact counts matter, behind
  a short timeout.
- **Effect:** ~120–280 serial IPCs (tail: up to ~6 s *per hung app*) → 1 local
  call (~ms). `list_apps` becomes a cheap, hang-proof first call; removes the
  inconsistent payload at >40 apps.
- **Risk:** Low. On-screen-only listing undercounts minimized/off-screen windows
  vs AX `AXWindows` (munim's **[doc]** semantics unverified for this edge);
  mitigate with a `window_count_source:"cg"|"ax"` field or AX-fallback for
  windowless pids the agent actually selects.

### #7 — `launch_app`: honest bounds, full window-wait budget, fewer polls
- **Change:** Cap the open-callback semaphore at `waitSeconds` (and honour
  `wait_seconds:0` as true fire-and-return: don't wait for the callback);
  use the full `waitSeconds` for `waitForFirstWindow` instead of `min(wait,3)`;
  also window-wait on the already-running path; cache the bundle id once outside
  the poll loop (kill per-100 ms `Bundle(url:)` re-reads, `AppLifecycle.swift:203`);
  use a short messaging timeout (≤0.3 s) for poll AX calls so a launching app's
  AX stall can't overrun the poll cadence by 2 s per iteration.
- **Effect:** Typical launch unchanged (returns on first window). Slow launches:
  −1 wasted tool call (no more windowless-app snapshot + retry). Worst case
  becomes the documented 10 s instead of ~25 s (15 s semaphore + 10 s poll).
  `wait_seconds:0` callers stop paying up to 6 s.
- **Risk:** Low. Larger window-wait budget only delays launches that would
  otherwise have returned unusable state; callers needing speed already have
  `wait_seconds:0`.

### #8 — Screenshot: cache shareable content, single overall deadline + fallback, fix JPEG double-encode
- **Change:** Cache `SCShareableContent` displays/screen info with a short TTL
  (refresh on capture error, retry once) — the munim `DisplayCache` shape
  **[bin]**. Replace 15 s+15 s serial timeouts with one ~5 s overall deadline and
  a `/usr/sbin/screencapture` fallback on timeout (munim precedent **[bin]**).
  In the JPEG path, resize directly (CGContext/vImage) or rely on the SCK config
  size — never PNG-encode to thumbnail; add the size guard `handleScreenshot`
  lacks (`Tools.swift:313` vs `:345`). Lower default longest side 1920 → 1400
  (munim parity **[doc]**); keep PNG default format for legibility.
- **Effect:** JPEG screenshots drop a full PNG encode+decode (est. 100–400 ms at
  1920 px, ~30–50 % of encode path). Default capture payload roughly halves
  (1.9× fewer pixels). Worst-case stall 30 s → ~5 s + fallback capture time;
  repeated screenshots save one SCK enumeration each (~tens–hundreds of ms).
- **Risk:** Low–medium. Cached `SCWindow` refs can go stale → capture the wrong/
  closed window; short TTL + refresh-on-error bounds this. `screencapture`
  fallback captures the display, not always the exact window — label it in meta
  when used (munim logs a warning **[bin]**).

### #9 — Window-scoped default walk + honest depth-truncation counter
- **Change:** Default root = main/largest window only (`window_index` semantics
  already partially implemented, `AXClient.swift:158`); `window:"all"` opt-in.
  Add `depth_truncated` counter (nodes not enqueued due to `max_depth`) and
  consider raising default depth 14 → 18 (munim **[doc]**) once #3 makes deep
  nodes cheap — depth rarely binds before the element budget in huge trees, but
  binds immediately in small deep trees (§1.4).
- **Effect:** Multi-window apps stop splitting the budget across windows (§1.2);
  deep small trees stop silently omitting controls, saving a guess-and-retry
  tool call. Pure-server cost near-neutral (budget still caps total visits).
- **Risk:** Low. Agents expecting all windows must opt in — document in schema;
  single-window is the overwhelmingly common benchmark shape.

### #10 — Action-path micro-costs: drop unconditional `activate()`, retune event sleeps
- **Change:** `type_text` (`Actions.swift:318`), `set_value` fallback (`:227`),
  and `select_text` fallback (`:277`) unconditionally call
  `AppLifecycle.activate(pid:, waitMs:150)` — bring-to-front + up-to-150 ms poll —
  even though events are posted to pid and AX focus was already set. Munim is
  background-first and only temp-focuses when required **[doc]**. Activate only
  if AX focus/posting verifiably fails. Reduce `EventPoster.post` sleep 12 ms →
  ~2–5 ms (keep larger gaps only around down/up pairs), raise unicode chunk
  20 → larger validated size, trim click's 80 ms post-sleep.
- **Effect:** `type_text` loses up to 150 ms (and a focus-theft side effect) per
  call; typing sleep floor drops from 1.2 s/1000 chars to ~0.2–0.5 s; click
  events floor 116 ms → ~40–60 ms. In 20-step `run_steps` bundles these add up.
- **Risk:** Medium for the sleep cuts (some apps drop coalesced keystrokes —
  validate per-app-type; keep 12 ms for `press_key` chords if needed), low for
  activate-on-failure-only. Note the already-active case costs ~0–20 ms today
  (poll breaks on first `isActive` check), so the win is mainly the
  background-app case + user-focus disruption.

### #11 — Per-call overhead: cache deny-list + audit writer
- **Change:** Cache `deny.txt` contents keyed by mtime (munim `PolicyStore`
  caches by path+stamp **[bin]**) instead of `String(contentsOfFile:)` on every
  mutating call (`Safety.swift:21`); reuse one `ISO8601DateFormatter`, ensure the
  audit directory once, keep one append handle; in `run_steps` avoid double
  audit (per-step records at `Tools.swift:389,398` *plus* the outer record at
  `MCPServer.swift:61`).
- **Effect:** Small per call (~1–5 ms; more in 50-step runs = 100 file opens
  today), but free and riskless; matters only once the walk is 3× slimmed.
- **Risk:** Negligible (mtime check preserves hot-reload semantics).

## 9. Top 5 fixes (summary)

1. **#1 Query/interactive as walk-time match budgets over a document-order scan**
   (munim semantics: cap = max matches, search past it). Kills the
   false-negative → `max_elements:5000` retry cycle on Safari-scale trees; turns
   "find one control" from 2–4 tool calls into 1. *Highest tool-call reduction.*
2. **#3 Slim the walk to ~3–4 IPCs/node** (role-conditional attrs, lazy
   `actionNames`/frame/help, batch via `CopyMultipleAttributeValues` if viable,
   abort dead nodes early). ~3× faster snapshots and `return_state`s across every
   app; prerequisite for #1's scan being affordable.
3. **#2 Interactive-only default outline** (prune layout, skip offscreen, scope to
   dialogs, emit cap 800). 5–10× smaller payloads per snapshot — the dominant
   *agent-side* latency/context saving — with `full` retained as opt-in.
4. **#5 `return_state` settle (adaptive, ≤2 s) + filtered, schema-documented
   snapshot.** Trades ≤2 s server time for −1 tool call on every
   asynchronously-updating action; removes spurious `TOGGLE_UNCHANGED` retries.
   (With #2/#3 the appended snapshot is also far cheaper than today's 13k-IPC
   full walk.)
5. **#4 Walk deadline + per-element abort.** Bounds the tail that no average-case
   optimisation fixes: a single hung app/WebKit subtree currently stalls the
   single-threaded server for tens of seconds; a 3–5 s deadline with partial,
   honestly-labelled results converts hangs into one retryable, scoped call.

Close behind: #6 `list_apps` via one `CGWindowList` call (hang-proof first call),
#7 launch bounds/window-wait honesty, #8 screenshot caching + JPEG single-encode
+ overall deadline. #10/#11 are cheap polish once the walk dominates less.

coreuse strengths to preserve while applying these: generation-stamped snapshots
with stale-id refusal, `truncated`/`dropped_queued` honesty counters (extend them
per #1/#9 rather than removing), errors-as-data, AXPress-first clicking, secure-field
redaction/refusal, and server-side `run_steps` batching (50 steps vs munim's 20 —
already a round-trip advantage; ensure settle/idempotence semantics stay per-step).
