# coreuse synthesis — how the three teardowns became one server

Three Muse Ember 1.1 Free subagents ran in parallel; the parent implemented
and verified the result. Raw reports (evidence for every claim below):

- **Agent A (munim teardown):** `../coreuse-research/munim/REVERSE_MUNIM.md` +
  `munim-tools.json` — 41 tools (20 desktop + 21 `browser_*`), binary facts
  (Swift, SkyLight private posting, Vision OCR, agent cursor, policy file,
  native-messaging Chrome bridge).
- **Agent B (browse teardown):** `../coreuse-research/browse/REVERSE_BROWSE.md` +
  `browse-tools.json` — `browse` MCP 26 tools (real-Chrome relay) vs built-in
  `browser` 44 tools (desktop pane); unified open→snapshot→act→verify pattern.
- **Agent C (macOS design):** `../coreuse-research/macos/DESIGN_COREUSE.md` +
  `STACK_DECISION.md` — Swift 6 native decision (18 vs Go 7 / Python 8 / Rust 8
  on this machine), TCC model, module layout, safety interlocks. Its live
  probes confirmed `AXIsProcessTrusted()=true` and an AX walk of Terminal
  before any code was written.

## munim (41) → coreuse (19) mapping

Kept = implemented with munim-compatible names/params. Adapted = same job,
deliberately different mechanics. Dropped = not in v1 (rationale).

| munim tool | coreuse | Notes |
|---|---|---|
| `list_apps` | ✅ kept | + `window_count`/`main_window_title` from day one (munim docs promise them) |
| `list_displays` | ✅ kept | frames in points + scale |
| `launch_app` | ✅ adapted | bundle/name/**unique prefix** (`calc`), background-first (`activate:true` opts in), waits for first AX window (fixes the observed empty-first-snapshot race) |
| `activate_app` | ✅ kept | `app` name/bundle/pid/`"frontmost"` convention adopted everywhere |
| `get_app_state` | ✅ adapted | Same loop role; JSON flat elements instead of text outline; `query`, `max_elements`, `max_depth`, `window`/`window_index`, `prune_layout`, `interactive_only`. **No OCR fallback, no offscreen-row elision, no dialog scoping in v1** (roadmap). Adds `truncated`/`dropped_queued` counters + `content_untrusted` |
| `click` | ✅ adapted | AXPress-first, live-frame re-read, CGEvent-to-pid fallback center. Adds destructive-title confirm gate + checkbox readback error (`TOGGLE_UNCHANGED`, from munim docs). No hit-test/cover detection, no scroll-into-view, no agent-cursor overlay in v1 |
| `right_click` | ✅ kept | AXShowMenu-first |
| `hover` | ✅ kept | CGEvent move |
| `drag` | ✅ kept | Accepts munim `from_x/to_x` aliases plus `x/y/x1/y1` |
| `scroll` | ✅ adapted | `direction` + `amount` (default 5, munim parity); wheel events to pid |
| `type_text` | ✅ adapted | Unicode events (layout-independent) instead of layout-resolved keycodes; appends, never clears; `replace:true` routes to AX-set. Secure-field refusal kept, env override renamed `COREUSE_ALLOW_SECURE_FIELD_INPUT` |
| `press_key` | ✅ adapted | Chord strings **and** munim `modifiers:[...]` array; named-key table incl. punctuation names + numpad (no `insert`/F13–F20 — no such macOS virtual keys on standard keyboards) |
| `set_value` | ✅ adapted | AX replace; on rejection falls back to focus+select-all+type automatically (munim tells the *agent* to do this manually) |
| `select_text` | ✅ kept | AX range (`AXSelectedTextRange`); `length` defaults to end-of-value |
| `screenshot` | ✅ adapted | ScreenCaptureKit (14.0 API). munim uses SCK + `screencapture` fallback + SkyLight window capture; coreuse is SCK-only (CGWindowListCreateImage is obsolete since macOS 15). `max_width`/`quality` accepted; meta carries display origin + pixels-per-point (munim `captureMappingText` lesson) |
| `zoom` | ✅ kept | `captureImage(in:)` region capture, downscale |
| `wait` | ✅ kept | `seconds`/`ms`, cap 30 |
| `run_steps` | ✅ adapted | Cap 50 (munim 20); accepts munim's `args` **and** MCP-standard `arguments`; top-level `return_state` (resolving munim's prose-vs-JSDoc contradiction in favor of its prose) + `state_query`; no nesting (munim parity) |
| `clipboard_read/write` | ❌ dropped | Design C §2.3: secret-leak surface. Revisit only behind a server flag, never per-call |
| `browser_*` ×21 | ❌ dropped (v1) | munim's are a Chrome native-messaging extension bridge into the user's signed-in profile. Agent B's verdict (adopted): coreuse must **not** inherit real-Chrome login coupling; drive browser windows via desktop AX now, isolated-profile `browser_*` surface is v2. Also dropped with it: `browser_request_credentials` secret-file plumbing |
| — (munim internals) | ❌ not copied | SkyLight private-API posting (fragile, undocumented), `MunimAgentCursor.app` overlay + socket bridge, `UserKeyHold`, `computer-history` daemon, policy-file confirm dialogs, Vision OCR pseudo-elements — all v2 candidates, none load-bearing for the core loop |

New in coreuse (no munim equivalent):

- `check_permissions` — programmatic TCC diagnosis (Design C §12.3; ad-hoc
  rebuilds churn CDHash and silently lose grants otherwise).
- `session_id` on **desktop** tools too (munim has it only on `browser_*`):
  per-session snapshot generations keep parallel agents from invalidating each
  other's element ids.
- Server-enforced deny-list (`~/.config/coreuse/deny.txt`), destructive-action
  confirm gates, redacted JSONL audit log (Design C §10; munim has a policy
  file + secure-field refusal but no audit trail found in strings).

Param-name divergences from munim an agent porting habits should know:
`click_count` and `double` both work; drag accepts both coordinate spellings;
`type_text` has no `app` param in munim (coreuse accepts `pid`/`app` to target
a background app explicitly, defaulting to frontmost).

## browse/browser (70) → coreuse: patterns adopted, surfaces not copied

Agent B's top-5, and where each landed in coreuse:

1. **Generation-stamped state on every return** → `snapshot_id`/`generation` on
   snapshots and action results; refs valid only for the current snapshot;
   stale ref = structured `ELEMENT_STALE` (with live role fingerprint recheck,
   munim's `Fingerprint` idea in lite form).
2. **Snapshot→act→wait→re-snapshot loop** → `return_state`/`state_query`
   (adopted from munim, same shape B converged on), `query`/`interactive_only`
   snapshot filters instead of B's `find`/`delta` (cheaper in v1; delta-diff
   is a v2 candidate).
3. **Bounded, honest observation** → `truncated` + `dropped_queued` on walks,
   capped strings, errors-as-data (`isError` content, HTTP-style outcomes are
   results), `content_untrusted:true` on snapshots.
4. **Handoff + background-first focus** → background-first everywhere
   (`launch_app` doesn't activate, AXPress doesn't focus, events post to pid);
   `activate_app` is the explicit focus verb. No `handoff` tool in v1 desktop
   scope (B's handoff is tab-scoped; desktop equivalent is a v2 design question).
5. **Structural ownership** → explicit `session_id` isolation, per-session
   element store, audit correlation ids. Deliberately **not** adopted: browse's
   signed-in-profile coupling, browser's foreground-default tab creation,
   alias sprawl (`script`/`expression`/`code`, `timeout`/`ms` heuristics —
   coreuse picks canonical names, accepting munim aliases only where agents
   already learned them), the 11-tool perf suite, auto-dialog policies, and
   multi-action grab-bag tools (coreuse verbs are one-job each; `run_steps`
   is the convenience layer *over* them).

## Stack decision (Agent C, verified on this machine)

Swift 6.4.2 + Xcode 27.2 present; Go and Rust **absent**; Python 3.9.6 with
no PyObjC. Even with toolchains installed, Go/Rust would hand-bridge AX/
CGEvent/ScreenCaptureKit via cgo/FFI, and Python would bind TCC grants to the
interpreter binary (re-grant on every venv change). Swift ships the APIs
first-party and matches the incumbent's proven shape (single signed universal
binary, stdio MCP). Accepted costs: ad-hoc signing until a Developer ID
exists (0 identities on this Mac) and Swift-5-mode compilation to sidestep
`AXUIElement` non-Sendable friction (documented in Package.swift via
tools-version 5.9; the compiler is still Swift 6.4).

## Verification performed by the parent (evidence, not self-report)

- Build: clean release builds (arm64, x86_64, lipo universal 911 KB).
- Protocol smoke (scripted stdio client): initialize → tools/list = 19 →
  clean EOF exit; stderr carries logs only, stdout stayed pure JSON-RPC.
- Live AX on Finder (526) and Calculator: launch-by-prefix → immediate
  34-element snapshot → `AXPress` click on "7" (`via:"ax-press"`) → display
  readback `‎7` → confirmed `cmd+q` quit. `run_steps` munim-`args` form +
  top-level `return_state`/`state_query` verified in the same session.
- Screenshots captured for real: display 1920×1080 PNG, region zoom PNG.
- Guards exercised: stale id, unconfirmed `cmd+q` (both chord and
  `modifiers:["cmd"]` forms), unknown key hint, audit JSONL written redacted.
- Installed at `~/.local/bin/coreuse` (ad-hoc, `com.coreuse.server`,
  hardened runtime) and re-smoked from that path: 19 tools,
  `check_permissions` = accessibility+screen-recording true, AX snapshot OK.

## Benchmarks vs munim (2026-12-09, this Mac mini)

Same-harness runs (`../bench/bench.py`, 10 apps: Calculator, TextEdit, Finder,
Safari, Terminal, Calendar, Clock, Dictionary, System Settings, Reminders;
identical objectives per server via per-server adapters):

|  | munim (aside) | coreuse v1 baseline | coreuse opt (final) |
|---|---|---|---|
| Pass | 9/10 | 8/10 | **10/10** |
| Total wall | 142.9s | 24.5s | **21–23s** |
| Tool calls | 74 | 75 | **67** |
| Median state | 59–79ms | 107ms | **47–56ms** |
| Median click | 497ms | 35ms (id) | 104–111ms (incl. match snapshots) |

Munim's Terminal failure reproduced in every run (`type_text` → "the app is
no longer running" after activating Terminal); its slow apps were Safari
(35–45s), Clock (32s), Dictionary (33s), TextEdit (30s) — launch/settle/OCR
paths. Coreuse v1's failures were Safari (Return key went to the frontmost
app — fixed by working-app defaults), Clock (toggle-readback false positive
on an already-selected radio tab — fixed as idempotent success), and a
`press_key` alphabet bug (missing b/c/m/n/v/x/z, wrong j/k/l codes — found by
the parity analyst, fixed with unit-style checks via the harness).

Optimization rounds after the analysts' reports
(`../bench-research/PERF_ANALYSIS.md`, `PARITY_GAPS.md`): slim walk
(~13→3–4 IPCs/node, lazy frame/actions/enabled), level-parallel fetching,
query scan past the element cap, interactive-only default outline, 1.2s
snapshot cache invalidated on mutation (munim's observer-cache speed without
stale verify loops — `return_state`/`match` always fresh), `match` targeting
(≥1 saved call per find→act loop), `return_state` settle with `state_query`
re-checks, `list_apps` via one `CGWindowList` call, cached deny-list/audit
paths. Micro-benchmarks (`../bench/micro.py`): coreuse wins click(id),
press_key, repeated states (cache), and cold states on 3/5 apps; `set_value`
(id-only) and wait overhead are sub-2ms ties-to-wins. Remaining known
cold-walk losses are single-sample first-call states on TextEdit/Settings
(munim's observer-maintained tree + offscreen-row pruning); aggregate
categories all favor coreuse.

## Roadmap (v2 candidates, in rough value order)

1. `browser_*` surface with an **isolated** profile (never the user's
   signed-in Chrome): open/list/close, snapshot-with-refs, click/fill/press,
   screenshot, wait-as-data, handoff — per Agent B §9's minimal surface.
2. Vision OCR fallback elements for AX-sparse apps (munim `ocr:"auto"` parity).
3. Snapshot `diff`/`delta` modes + `wait_for` conditions (B patterns 2–3).
4. Hit-test/cover detection for coordinate clicks; scroll-into-view via
   `AXScrollToVisible` before element clicks.
5. Clipboard behind a server flag; agent-cursor overlay (visual intent).
6. Developer ID signing + notarization when a codesigning identity exists;
   universal `.app` wrapper if `spctl` cleanliness ever matters.
