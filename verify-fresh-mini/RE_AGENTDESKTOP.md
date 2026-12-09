# Reverse engineering: agent-desktop 1.4.0 (static analysis, Mac Mini)

Date: 2026-12-09. Host: Mac Mini via `ssh -o BatchMode=yes mini`.
Package: `~/.local/node-v22.18.0-darwin-arm64/lib/node_modules/agent-desktop/`
Bin: `~/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop` -> `../lib/node_modules/agent-desktop/bin/agent-desktop`

Method / scope compliance:

- Static inventory (`find`, `file`, `otool -L`, `nm`, `strings`) plus ONE allowed
  dynamic probe: `agent-desktop mcp` over stdio JSON-RPC with `initialize` +
  `tools/list` only. No `tools/call` was issued. No snapshot/click/launch or any
  GUI-driving command was run. `aside`/`munim` were never run.
- Waited for the background install: first check absent, found on the next
  30 s poll (`~/.local/.../agent-desktop/` present). Did not reinstall.
- Numbers in §4 are re-read directly from the v3 JSONs in
  `~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/`
  (`agentdesktop-results.json`, `coreuse-results.json`, and `VERDICT_V3.md`
  there for narrative). Medians below are the JSON `medians` fields, verified
  by re-parsing, not copied prose alone.
- Anything not provable from files/strings/tools-list is marked **UNVERIFIED**.

Conventions: `PKG` = the package dir above. JS line numbers are real file
lines (`cat -n`). Native-binary evidence is quoted as a short `strings`
snippet plus, where present, the embedded Rust source path (`crates/...:NN`)
that the binary itself contains. Binary strings are often concatenated
without separators, so quotes may run words together.

---

## 1. Inventory

32 MB total, 28 files, 3 subdirs (`bin`, `lib`, `scripts`). There is no JS
implementation source in the tarball: the product is prebuilt native binaries
plus a Node postinstaller. Sizes (bytes):

| File | Size | Type (file) |
|---|---:|---|
| `bin/agent-desktop` | 4,139,616 | Mach-O 64-bit arm64 (hardlink to darwin-arm64, same inode) |
| `bin/agent-desktop-darwin-arm64` | 4,139,616 | Mach-O 64-bit arm64 |
| `bin/agent-desktop-darwin-x64` | 4,921,692 | Mach-O 64-bit x86_64 |
| `bin/agent-desktop-linux-arm64` | 6,099,464 | ELF aarch64, stripped |
| `bin/agent-desktop-linux-x64` | 7,582,368 | ELF x86_64, stripped |
| `bin/agent-desktop-win32-arm64.exe` | 3,632,128 | PE32+ Aarch64 |
| `bin/agent-desktop-win32-x64.exe` | 4,177,920 | PE32+ x86-64 |
| `bin/agent-desktop-macos-helper` | 546,928 | Mach-O arm64 (hardlink/copy of darwin-arm64 helper) |
| `bin/agent-desktop-macos-helper-darwin-arm64` | 546,928 | Mach-O arm64 |
| `bin/agent-desktop-macos-helper-darwin-x64` | 571,964 | Mach-O x86_64 |
| `bin/agent-desktop-linux-clipboard-owner-linux-arm64` | 512,640 | ELF aarch64 |
| `bin/agent-desktop-linux-clipboard-owner-linux-x64` | 586,512 | ELF x86_64 |
| 11 x `bin/*.sha256` sidecars | 65 each | ASCII hex digest (one per binary+helper) |
| `lib/platform.js` | 2,397 | ASCII text (89 lines) |
| `lib/windows-bin.js` | 1,866 | ASCII text (39 lines) |
| `scripts/postinstall.js` | 12,862 | Node script (408 lines) |
| `package.json` | 856 | JSON (46 lines) |
| `README.md` | 10,105 | Markdown (190 lines) |

`bin/agent-desktop` and `bin/agent-desktop-darwin-arm64` share inode
41293149 (link count 2): the postinstaller hardlinks the platform binary to
the canonical `agent-desktop` name — `scripts/postinstall.js:216-218`
`linkSync(binaryPath, temporary); renameSync(temporary, entryPath)` with log
`'Native binary linked: each call runs without the Node launcher.'`
(`scripts/postinstall.js:186,218`).

### package.json

- `name`/`version`: `agent-desktop` / `1.4.0` (`package.json:2-3`)
- Description: "Reliable computer use for AI agents — observe and operate
  desktop apps via native accessibility trees" (`package.json:4`)
- License Apache-2.0 (`package.json:5`); repo/homepage point to
  `github.com/vercel-labs/agent-desktop` (`package.json:6-10`)
- Bin: only `{"agent-desktop": "bin/agent-desktop"}` (`package.json:11-13`)
  — the native binary itself, not a JS launcher.
- Scripts: only `postinstall` (`package.json:14-16`); no `dependencies`, no
  `devDependencies`, no `main`/`exports` fields at all in the file.
- Shipped files: `bin`, `lib`, `scripts` only (`package.json:17-21`).
- `engines.node >=18` (`package.json:22-24`); `os: darwin/win32/linux`,
  `cpu: arm64/x64` (`package.json:37-45`).

### Installer behaviour (the only JS logic)

- Platform table maps 6 keys to Rust targets + binary/helper names,
  `lib/platform.js:7-44`; darwin entries carry the macOS helper,
  linux entries carry a clipboard-owner helper
  (`lib/platform.js:4-5,11,17,23,29`).
- If the bundled platform binary+helper already match their `.sha256`
  sidecars it reuses them (`scripts/postinstall.js:332-349`); otherwise it
  downloads `agent-desktop-v<ver>-<target>.tar.gz` + `checksums.txt` from
  GitHub Releases via `curl --retry 3` with a 60 s timeout
  (`scripts/postinstall.js:54-66,351-370`), verifies SHA-256
  (`scripts/postinstall.js:68-84,364-368`), validates the archive member
  list exactly (`scripts/postinstall.js:126-139`), extracts to a staging dir
  (`:141-170`), installs each executable atomically with digest re-check and
  a fresh `.sha256` sidecar (`:86-100`), hardlinks `bin/agent-desktop`
  (`:199-231`), and runs `<binary> version` once "so it stops command hosts
  that earlier versions left running" (`:188-197`).
- Overrides: `AGENT_DESKTOP_SKIP_DOWNLOAD=1` (`:272`), custom binary via
  `AGENT_DESKTOP_BINARY_PATH` (`:302-325`), custom helper via
  `AGENT_DESKTOP_MACOS_HELPER_PATH` which "must be an absolute path"
  (`:36,115-124`).

### Native binaries

- Stripped Rust binaries (only `__mh_execute_header` exported, `nm -gU`).
  `otool -L bin/agent-desktop-darwin-arm64` shows system frameworks only:
  `ApplicationServices`, `AppKit`, `CoreGraphics`, `CoreFoundation`,
  `Foundation`, `Carbon`, `QuartzCore`, `CoreImage`, `ImageIO`, `libz`,
  `libiconv` — i.e. AX/CG/AppKit direct linking, no bundled JS runtime.
- Embedded source paths prove the crate layout, e.g.
  `crates/core/src/commands/snapshot.rs:58`,
  `crates/core/src/ref_action/mod.rs:221`,
  `crates/macos/src/actions/dispatch.rs:43`,
  `crates/macos/src/actions/physical_click.rs:44`,
  `crates/macos/src/input/keyboard/mod.rs:14`,
  `crates/macos/src/input/mouse/mouse_drag.rs:22`,
  `crates/macos/src/system/launch.rs`,
  `crates/macos/src/system/permissions/permission_helper.rs`,
  `crates/macos/src/input/clipboard/clipboard_helper_protocol.rs` (helper).
  47 unique `crates/...rs:NN` panic/log locations in the main binary.
- README states the architecture plainly: CLI and C library "both run the
  same core, which reaches the OS only through `PlatformAdapter`. Each
  binary is built for one OS and talks to that OS's accessibility API"
  (`README.md:82-89`); macOS = AX API, Windows = UI Automation,
  Linux = AT-SPI (`README.md:143-151`). No model inside; the JSON envelope
  version is `2.7` (`README.md:45`).
- The macOS helper is the clipboard helper: its strings contain
  `AGENT_DESKTOP_MACOS_HELPER_MODE/PROTOCOL/BUILD` with
  `1.4.0:aarch64-apple-darwin:10.15`, `..._TOKEN`, `..._OUTPUT_FD`,
  `..._DEADLINE_MS`, and the macOS skill says "Every clipboard command runs
  the packaged `agent-desktop-macos-helper` beside the binary, and it is
  checked before launch: a regular file (not a symlink) owned by you,
  executable, one link, no group or world write, no ACL..." (embedded
  `agent-desktop-macos` skill, binary strings). Main binary mirrors this:
  `"The packaged macOS clipboard helper is missing or invalid"` +
  `"Helper must be an owner-matched, executable, single-link regular file
  with no group/world writes"`.

## 2. MCP tool surface (75 tools, from tools/list)

`initialize` result: `_meta.io.modelcontextprotocol/serverInfo =
{"name":"agent-desktop","version":"1.4.0"}`, `capabilities.tools = {}`,
`protocolVersion 2024-11-05`, instructions stating each tool "runs the
agent-desktop CLI command of the same name and returns its JSON envelope",
global flags (`--session/--agent-id/--headed/--wait-for/--trace`) are fixed
at server start and cannot be passed per call, and refs go stale
(`STALE_REF`/`AMBIGUOUS_TARGET` -> re-snapshot). `tools/list` returned
**75 tools**. README counts "61 command names, 57 operational commands"
plus 4 that refuse (key-down/up, mouse-down/up) (`README.md:128`); MCP
splits grouped CLI subcommands (session/trace/sandbox/skills/cursor-overlay)
into separate tools, hence 75.

All tools, one-line purpose (from `description`) + key args (`required`*
marked in inputSchema; props from tools/list):

Observe:
- `desktop_snapshot` — Capture accessibility tree as structured JSON with @ref IDs. Args: app, window_id, surface, root, skeleton, compact, interactive_only, include_bounds, max_depth, force_electron_a11y, timeout_ms.
- `desktop_find` — Search elements by role/name/value/text. Args: app, window_id, surface, root, role, name, value, text, description, exact, native_id, states, first/last/nth/count/limit, timeout_ms.
- `desktop_screenshot` — PNG screenshot of an app window. Args: app, window_id, screen, output_path.
- `desktop_get` — Read element property text/value/title/bounds/role/states. Args*: ref_id, property.
- `desktop_is` — Check visible/enabled/checked/focused/expanded/selected. Args*: ref_id, property.

Act on a ref (all take `ref_id`* + most take `timeout_ms`):
- `desktop_click` — Click via accessibility press action.
- `desktop_double_click` — Physically double-click; requires --headed.
- `desktop_triple_click` — Triple-click; returns POLICY_DENIED when physical input disabled.
- `desktop_right_click` — Context menu semantically, or physically with --headed.
- `desktop_type` — Insert text into text target. Args: text, interval_ms, timeout_ms.
- `desktop_set_value` — Set value via accessibility attribute. Args: value.
- `desktop_clear` — Clear value to empty string.
- `desktop_focus` — Set keyboard focus.
- `desktop_select` — Select option in list/dropdown. Args*: ref_id, value.
- `desktop_toggle` / `desktop_check` / `desktop_uncheck` — checkbox/switch (check/uncheck idempotent).
- `desktop_expand` / `desktop_collapse` — disclosure/tree item.
- `desktop_scroll` — Scroll element. Args: direction (up/down/left/right), amount.
- `desktop_scroll_to` — Scroll element into visible area.

Keyboard + physical mouse (headed-gated, see §4):
- `desktop_press` — Send key combo (return, escape, cmd+c, shift+tab...). Args*: combo; app, window_id, force.
- `desktop_key_down` / `desktop_key_up` — Hold/release key; fails closed in stateless mode, use press. Args*: combo, force.
- `desktop_hover` — Move cursor to element center or coords; requires --headed. Args: ref_id, xy, duration, timeout_ms.
- `desktop_drag` — Drag element/point to element/point; requires --headed. Args: from/to refs or from_xy/to_xy, duration, drop_delay, timeout_ms, wait_for_scope.
- `desktop_mouse_move` — Move cursor to absolute coords; requires --headed. Args*: xy.
- `desktop_mouse_click` — Click at absolute coords; requires --headed. Args*: xy; button, count, modifiers.
- `desktop_mouse_down` / `desktop_mouse_up` — Press/release button at coords; fails closed stateless. Args*: xy; button, modifiers.
- `desktop_mouse_wheel` — Wheel at absolute coords; requires --headed. Args*: x, y; dx, dy, modifiers.

Apps and windows:
- `desktop_launch` — Launch app, return once process running; --activate waits for a window, --cdp verifies DevTools endpoint. Args*: app; args, env, cwd, timeout, no_attach, activate, cdp.
- `desktop_close_app` — Quit gracefully (--force to terminate). Args*: app, force.
- `desktop_list_apps` — List running GUI apps. Args: app filter, timeout_ms.
- `desktop_list_windows` — List visible windows. Args: app, timeout_ms.
- `desktop_list_displays` — Displays with bounds + scale factor. No args.
- `desktop_focus_window` — Bring window to front, confirm OS focus. Args: app, window_id, title.
- `desktop_resize_window`* (width,height) / `desktop_move_window`* (x,y) / `desktop_minimize` / `desktop_maximize` / `desktop_restore` — window geometry/state; app/window_id selectors.
- `desktop_list_surfaces` — List AX surfaces (window/menu/sheet/...). Args: app.
- `desktop_open_system_surface` — Open shell surface (dock, menu-bar-extras...). Args*: surface.

Notifications / clipboard / wait / system:
- `desktop_list_notifications` (app, limit, text), `desktop_dismiss_notification`* (index; expected_app/expected_title), `desktop_dismiss_all_notifications` (app), `desktop_notification_action`* (index, action).
- `desktop_clipboard_get` (format, out), `desktop_clipboard_set` (text, image, file_url), `desktop_clipboard_clear`.
- `desktop_wait` — Wait for ms, element, text, window, event, surface, menu, notification. Args: ms, element, text, window, window_id, app, event, surface, menu, menu_closed, notification, predicate, value, action, count, timeout.
- `desktop_status`, `desktop_permissions` (guide, request), `desktop_version` — health/permissions/version.
- `desktop_batch`* — Bounded sequential non-atomic JSON command batch. Args: commands_json, stop_on_error, timeout_ms.

Sessions / skills / trace / overlay / sandbox:
- `desktop_skills_list`, `desktop_skills_get`* (name; reference, full), `desktop_skills_path`.
- `desktop_session_start` (name, cursor, multi_agent, no_trace, screenshots), `desktop_session_end` (id), `desktop_session_list`, `desktop_session_gc` (ended, older_than).
- `desktop_trace_show` (event, limit), `desktop_trace_export` (out, limit).
- `desktop_cursor_overlay_enable` (motion/style args: travel_ms, label, accent, ...), `desktop_cursor_overlay_disable`.
- `desktop_sandbox_install` (provider), `desktop_sandbox_create`* (name, provider, set), `desktop_sandbox_start/stop/status`* (name), `desktop_sandbox_list`, `desktop_sandbox_rm`* (name), `desktop_sandbox_exec`* (name, args) — the only tool whose output is the guest command's raw stdout, not an envelope (initialize instructions).

## 3. Mechanisms

### 3.1 Snapshot: native AX tree walk, qualified refs, surface model

- Reads the platform accessibility tree — macOS AX API (`README.md:12,147`;
  binary imports `_AXUIElementCopyAttributeValues`,
  `_AXUIElementPerformAction`, `_AXUIElementSetAttributeValue`,
  `_AXUIElementSetMessagingTimeout`, `_AXUIElementCopyElementAtPosition`).
- Output is a JSON tree (`role`, `name`, `children`, `available_actions`)
  with a ref per actionable node (`README.md:43-62`): refs are qualified
  `@<snapshot_id>:e<N>` in depth-first order; "A bare `@e8` is rejected with
  `INVALID_ARGS`" (`README.md:64-65`); underscore skill text: "snapshot
  emits qualified refs such as @s8f3k2p9:e1 in depth-first order; they embed
  their snapshot ID".
- `snapshot` args encode the traversal budget: observation deadline
  default **3000 ms** ("raise for slow Chromium settles"), max depth
  default **10**, plus `interactive_only` (-i), `compact` (collapse
  single-child unnamed nodes), `skeleton` (shallow overview with
  `children_count`), `--root <ref>` drill-down, `--surface`
  (window/menu/menubar/sheet/popover/alert/focused), `window_id` scoping,
  `include_bounds`, `force_electron_a11y` (strings: "Assume Chromium
  renderer accessibility is forced (skips activation guidance)";
  `AXEnhancedUserInterface` activation strings: "Chromium accessibility is
  enabled by the adapter when needed").
- Identity: macOS skill — "Native AX element tokens identify individual
  controls, including twins. A stale token never falls back to a look-alike
  search." Tokenless elements must be unique in the window or inside the
  nearest unique ancestor at capture *and* resolution (core skill, binary
  strings). Results carry `complete`/`truncated`/`identity_unproven`;
  "complete: false or truncated means missing evidence, not absence".
- Several windows -> `AMBIGUOUS_TARGET` with candidate window ids in
  `error.details`; pass `--window-id` (`README.md:66-67`). This is exactly
  the v3 Finder/SystemSettings behaviour (§4).
- Post-action attached waits (`--wait-for/--wait-for-gone "<role>:<text>"`,
  default timeout **30000 ms**) "observe the ref's original process.
  Window-owned refs stay pinned to their original window" (`README.md:72-76`).

### 3.2 Clicks / typing: semantic-first tiers, actionability preflight, verified read-back

Delivery is a step chain ("steps_tried" in results; "No step delivered the
action: every step answered false or named an affordance the element does
not carry"). Embedded mechanism names in the binary, in order-of-appearance:

`AXPress`, `AXOpen`, `AXConfirm`, `AXShowMenu`, `CGClick`, `activate_descendant`,
`select_within_container`, `show_menu`, `expand_verified`, `collapse_verified`,
`IncrementTo`, `DynamicFocusThenClearByKeyboard`, `scroll_to_visible_verified`,
`CellEditorWrite`, `PIDTargetedReplaceText`, `AXCollapse`, `AXExpanded`...

Concretely:

- **Click (single):** semantic AX action first = AXPress on the ref
  ("Click element via accessibility press action", tools/list). Right-click
  semantic route = AXShowMenu ("The target did not support AXShowMenu or
  AXPress — Use click to open the control, then snapshot the menu").
  Physical tier = CGEvent mouse event at the element's live center
  ("AX action failed, falling back to CGEvent click" string; imports
  `_CGEventCreateMouseEvent`, `_CGEventPost`, `_CGEventPostToPid`),
  reachable only headed (§4). Double-click has no semantic route at all:
  "Physically double-click element; requires --headed" / "Use a headed
  physical double-click or triple-click; the semantic routes cannot repeat
  a click."
- **Actionability preflight (before dispatch):** live re-read of the target
  checking visible / stable / enabled / foreground / supported_action /
  policy, with bounds-hash stability sampling ("live bounds stability has
  not been sampled", "bounds changed after the stability window",
  "waiting for stable live bounds observations", "occluded by another
  element", "hit-test evidence..."), identity re-verification ("Resolved
  element changed identity/role before dispatch"), and process-instance
  pinning ("Headed input requires target process-instance identity").
  Failures surface as per-check `details.checks[]` (seen verbatim in v3,
  §4) and `actionability_timeout` after the wait budget. This preflight is
  the main latency adder vs a raw AXPress (see §3.5).
- **Typing tiers:** `type` needs a semantic text-write or physical keyboard
  focus ("'type' needs physical keyboard focus, which headless mode does
  not allow"; "Use 'type' in current headed mode for physical keyboard
  input; ... use clipboard-set and the app's paste shortcut, then verify").
  `set-value` is the headless route: AXUIElementSetAttributeValue(AXValue)
  ("Set element value directly via accessibility attribute"), with fallback
  chains named `PIDTargetedReplaceText` / `PIDTargetedUnicodeText`
  (CGEventPostToPid Unicode text to the target pid; string
  `"keyboard: synthesize Unicode text"`, `"keyboard: synthesize atomic key
  press"`, `crates/macos/src/input/keyboard/mod.rs:14,51`) and, for grid
  cells, `CellEditorWrite` (press cell -> type into its editor -> commit
  with Return, macOS skill). `type` budget: "default 5000 plus 30 per
  character of TEXT; 0 disables the wait"; `interval_ms` 1-2000 types one
  keystroke per interval. `--stdin` keeps text out of argv (128 KiB limit
  for set-value; README `README.md:77`).
- **Verification is built in, not optional:** every action returns
  `data.disposition` (`delivered_verified` / `delivered_unverified` /
  `delivery_uncertain` / `not_delivered` / `unknown`) plus `retry` safety
  ("repeat an action only when retry is safe"; "Only `not_delivered`
  permits a safe retry"). Post-action read-back compares element value /
  expanded / checked state etc. ("AX success alone does not prove an
  application effect. Verify the result independently"). v3 Reminders is
  the worked example: ancestor click delivered but
  `effect` unverifiable -> `ACTION_FAILED ... delivered_unverified,
  retry=unsafe`, correctly not retried.

### 3.3 Launch semantics

- Default: "Launch application and return once its process is running;
  --activate waits for a window, --cdp verifies a DevTools endpoint"
  (tools/list). Whole-launch budget default **30000 ms**
  ("Upper bound in ms for the whole launch").
- macOS path is NSWorkspace-based with completion callback + libproc
  identity verification (`crates/macos/src/system/launch.rs`,
  `launch_completion.rs`, `launch_plan.rs`, `launch_workspace.rs`):
  "NSWorkspace failed to launch the requested application", "Launched
  application changed after libproc identity verification", backpressure
  `launch_completion_backpressure` if too many completions outstanding.
  Launch options (args+env) capped at one MiB
  ("Launch argument and environment data exceeds one MiB").
- Attach semantics: "By default `launch` attaches to a running instance and
  sends nothing" — attached result carries the pre-existing pid; `--no-attach`
  fails `ACTION_FAILED/not_delivered` if already running; arguments never
  attach silently (on macOS an explicit file path opens as a document;
  "is already running and its arguments can only reach a new process...
  close the running instance and launch again"). No exact `--cwd` on macOS
  LaunchServices ("Remove --cwd, or start the app through a dedicated
  launcher script").
- "launch returns when a window is seen, when the launched process and
  everything it started have exited without one, or at the timeout"; a
  launcher that hands off to another process ends `delivered_unverified`
  without `window` and suggests `list-windows` (core skill). `--cdp` owns
  the DevTools switches on a *fresh* Chromium process only; a running app
  returns `cdp_requires_fresh_launch` (close-app first); the port is
  unauthenticated loopback (core skill warning).

### 3.4 Headless policy: POLICY_DENIED and its neighbours

Default mode is strict headless semantic delivery: "Prefer physical
delivery... Default is strict headless semantic delivery" (`InteractionArgs`
strings); core skill: "Every operation runs headless... Some operations
exist only in headed mode and return `POLICY_DENIED` headless. Then stop
and tell the user... Never add `--headed` on your own". FFI mirror:
`AD_POLICY_KIND_FOCUS_FALLBACK (1)` allows focus without cursor movement,
`AD_POLICY_KIND_HEADED (2)` allows physical delivery; otherwise foreground-
taking actions return `AD_RESULT_ERR_POLICY_DENIED`.

Denied headless (returns `POLICY_DENIED`, nothing delivered):

- **hover** — "Move cursor to element center or coordinates (requires
  --headed)"; runtime message: "hover moves the pointer, which the
  interaction policy does not allow" (`details.effect: cursor_move`).
  `hover --duration` is additionally impossible stateless: "a stateless
  process cannot guarantee cursor ownership during a dwell".
- **drag, mouse-move, mouse-click, mouse-wheel** — all "requires --headed".
- **double-/triple-click** — physical only (see §3.2).
- **physical-fallback clicks** — when no semantic route exists:
  "direct semantic delivery is unavailable and physical fallback is
  denied" (Reminders v3) and "action requires cursor movement but policy
  denies it"; screens/buttons inside popovers (`kind: popover_command` —
  share items take the front), menu/dialog-opening actions can refuse
  before delivery (ellipsis label "predicts a dialog").
- **restore of minimized / minimize of focused window** — "the system
  raises or moves focus" (macOS skill). Also clipboard writes in policy
  contexts ("writes the user's clipboard, which the interaction policy
  does not allow").

Related but distinct refusals (important for §4):

- **Modifier chords to background apps** are NOT `POLICY_DENIED`:
  `press` with cmd/ctrl/alt + `--app` headless fails `ACTION_FAILED`
  with `details.cause: background_chord`, `check: process_focus`,
  `physical_delivery_started: false`, disposition `not_delivered`,
  retry safe — nothing is sent. Only `return`/`escape` run as AX actions
  on the focused element headless, and "A modifier shortcut never runs a
  menu item: click the item" (macOS skill). v3: TextEdit `cmd+n` and
  Terminal `ctrl+c` both hit exactly this.
- **Dangerous shortcuts:** "Key combo '' is blocked for safety; pass
  --force to override" / "Send the combo even if the adapter flags it as a
  dangerous shortcut" (`press --force`). The exact blocked set is
  **UNVERIFIED** — adjacent string-table tokens include
  `cmd+q cmd+shift+q cmd+alt+esc ctrl+cmd+q`, consistent with a quit/lock
  family blocklist, but the binary strings do not prove membership.
- **Stateless holds fail closed:** `key-down/key-up/mouse-down/mouse-up`
  return `ACTION_NOT_SUPPORTED` ("Standalone key-down/key-up is
  unavailable in stateless mode... spanning key holds require a
  daemon-owned session that can release keys after disconnect");
  headless mouse holds return `POLICY_DENIED` first (core skill).
- **Field-type refusals:** file-name field writes
  `ACTION_NOT_SUPPORTED` ("could falsely imply a renamed file"); Terminal
  shell `type` -> `POLICY_DENIED`, `set-value` -> `ACTION_NOT_SUPPORTED`
  in v3 (no semantic text-write action on that element).

### 3.5 Polling / timeout constants (latency anatomy)

String-evidenced defaults (binary help/skill text):

| Constant | Value | Source string |
|---|---|---|
| snapshot observation deadline | 3000 ms | "Observation deadline in milliseconds (default 3000...)" |
| find traversal deadline | 5000 ms | "Traversal deadline in milliseconds (default 5000...)" |
| list-windows inventory deadline | 5000 ms | "Inventory deadline in milliseconds (default 5000)" |
| type wait budget | 5000 + 30 ms/char | "default 5000 plus 30 per character of TEXT" |
| type interval_ms range | 1–2000 ms/keystroke | structs help |
| --wait-for/--wait-for-gone timeout | 30000 ms | "Maximum wait time... (default: 30000)" |
| launch whole budget | 30000 ms | "Upper bound in ms for the whole launch" |
| batch wall budget | 60000 ms | "Absolute wall-clock budget for the whole non-atomic batch" |
| drag drop-delay default | 500 ms (150 Linux) | "Hold over the destination... default 500 (150 on Linux)" |
| drag caps | duration ≤60000, drop ≤30000 ms | "Drag drop delay must not exceed 30000ms" |
| stdin text cap (set-value) | 128 KiB | "stdin text exceeds the 128 KiB limit" |
| launch args+env cap | 1 MiB | "exceeds one MiB" |
| AX messaging | `AXUIElementSetMessagingTimeout` imported | symbol table |
| sandbox provider waits (shell) | sleep 0.1 x300 start; 0.2 x120 stop | embedded provider.sh |

Polling loops exist in core (`crates/core/src/ref_action/ref_action_poll.rs`,
`ref_action_wait.rs`, `live_locator/*` in the binary's file list) and the
wait/observation paths "poll until element/text/window/event matches", but
the exact poll interval is a compiled numeric constant that does **not**
appear as a string: **UNVERIFIED** (no interval value found in strings).

Why v3 agent-desktop is slower per call than a single AX op, structurally:
(1) fresh full AX walk per snapshot with a 3 s observation deadline and
completeness accounting — no result cache is mentioned anywhere in strings
(contrast coreuse's 4 s cache, §5); (2) per-action live actionability
preflight with bounds-stability sampling, hit-test and identity
re-resolution before dispatch, plus post-action verified read-back (§3.2);
(3) inventory stabilization waits for list-windows/list-apps
("inventory did not stabilize before the deadline", "window inventory
timed out... Retry after WindowServer finishes updating the window
inventory"); (4) mutation serialization via the interaction lease (§3.6)
— waiters "consume their command deadline" waiting for the lease. The v3
TextEdit outlier fits: `desktop_click` TIMEOUT at elapsed 5002 ms,
`kind: actionability_timeout`, phase `preflight` (agentdesktop-results.json
TextEdit detail) — i.e. the preflight burned its whole budget, then the
safe-retry succeeded. **UNVERIFIED** that the click preflight budget is
exactly the 5000 ms type-style default; 5002 ms elapsed is observed, the
constant is not string-proven.

Batch is the designed counterweight: sequential, non-atomic, bounded
(60000 ms wall), entries keep their own dispositions, outer `ok:true` can
hide entry failures; it runs in one process, amortizing process startup
and ref resolution. v3 server-elapsed figures are in §4.

### 3.6 Permission model, sessions, lease, state root

- macOS needs **Accessibility granted** for observation/actions, plus
  **Screen Recording granted** for screenshots (`desktop_status` reports
  `permissions.accessibility/screen_recording/automation` each as
  `{state,...}`; tools/list description). Grant target is the *launching
  app* (Terminal/Codex/...) and the binary if listed separately — "a new
  CLI call sees a new grant; a batch retains its process's cached report"
  (macOS skill). `permissions` check does not prompt; `permissions
  --guide/--request` runs a "bounded isolated helper"
  (`crates/macos/src/system/permissions/permission_helper.rs`; env tokens
  `AGENT_DESKTOP_PERMISSION_HELPER=v1`, `..._TOKEN`, `..._PARENT_PID`...).
  Whether that helper is a self-re-exec of the main binary is
  **UNVERIFIED** from strings alone. Checks use `AXIsProcessTrusted()`
  (hosting executable's trust, FFI skill) and `CGPreflightScreenCaptureAccess()`.
- Denials: `PERM_DENIED` (Accessibility/Screen Recording/state-root),
  distinct from `POLICY_DENIED` (§3.4) and `ACTION_NOT_SUPPORTED`.
- State root `~/.agent-desktop` (env `AGENT_DESKTOP_HOME`, absolute path
  only) must be private: `PERM_DENIED` "private file parent is accessible
  by group or other users" / "not owned by the effective user" — fix is
  `chmod 700` or a fresh root (macOS skill troubleshooting table).
  Snapshots/screenshots/clipboard/session artifacts are declared sensitive
  (`README.md:14`).
- **Interaction lease:** "Desktop mutations take the same cross-process
  interaction lease as the CLI; reads take no lease and carry finite
  deadlines" (FFI skill). Read+read may run concurrently; mutation+
  mutation serializes per OS user and the waiter consumes its deadline
  (`interaction_process_lock_timeout`). The lease does not make multi-step
  workflows atomic — same-window edits must be serialized by the caller.
- **Sessions/refs scope:** `session start` creates a manifest dir; refs are
  session-scoped ("Refs belong to their snapshot and session"; pass
  `--session`/`AGENT_DESKTOP_SESSION`). Multi-agent cursors require
  `--agent-id` (1–64 chars) per agent. Sessions trace by default (JSONL),
  `trace export` renders a self-contained HTML viewer.
- The clipboard **helper binary** runs beside the main binary with an
  authenticated token/FD protocol (§1) and is integrity-checked before
  every clipboard launch (regular file, owner-matched, single-link, no
  group/world write, no permissive ACL, parent dirs owned by user/root
  and not group/world-writable unless sticky) — failures are
  `ACTION_NOT_SUPPORTED` (`clipboard_helper_invalid/not_found`) with the
  failed rule in `platform_detail`, never an empty-clipboard illusion.
- Cursor overlay is presentation-only (own renderer process/socket,
  `crates/macos/src/system/cursor_overlay/*`), "sends no input, and needs
  no --headed"; travel defaults 90–320 ms are cosmetic, not input timing.

## 4. Parity vs coreuse (20 tools)

Coreuse tools (from v3 `coreuse-results.json` `tools`, count 20):
`check_permissions, list_apps, list_displays, launch_app, activate_app,
get_app_state, click, right_click, hover, drag, scroll, set_value,
select_text, type_text, press_key, close_window, screenshot, zoom, wait,
run_steps`. Agent-desktop MCP tools: 75 (§2).

### Coreuse has, agent-desktop lacks (or materially weaker)

| Coreuse | Agent-desktop status |
|---|---|
| `check_permissions` (with `prompt:true` arg) | `desktop_permissions` exists (nested states; guide/request args) — equivalent-ish, but coreuse's one-shot prompt-once flag has no direct MCP arg named here |
| `activate_app` (bring to front + poll until active, default 150 ms) | No standalone activate tool; `desktop_focus_window` (front+confirm) and `launch --activate` cover parts |
| `hover` working headless (moves pointer, opens menus) | **Headed-only; `POLICY_DENIED` headless** (§3.4) — the starkest functional gap |
| `drag` headless-capable synthetic drag | Headed-only tool |
| `select_text` (AX char-range select; Cmd+A fallback) | No char-range select tool (`desktop_select` picks a dropdown/list option value). **UNVERIFIED** whether any ref action selects text ranges; binary mentions `AXSelectedText` only as a read |
| `close_window` (AXClose on one window) | No close-window tool; `desktop_close_app` quits the app, minimize/maximize/restore exist |
| `zoom` (region capture + downscale) | No zoom tool; `desktop_screenshot` is whole window/display PNG |
| `wait` as bounded sleep (max 30 s) paired with cache-aware re-snapshot | Different, not lacking: AD `wait` is condition/event-based — strictly richer, but no plain "sleep N ms" semantics except `wait --ms` mode (wait props include `ms`) |
| Per-call `return_state`/`state_query`/`settle_ms`, `match{query,role,index}` server-side targeting, `confirm` for destructive titles, deny-list `allow_denied_app` audit override | AD has attached `--wait-for` selectors and `find`, but no match-targeting or return_state args in tools/list schemas; no app deny-list concept found (protection is via TCC + policy, e.g. Finder close `INVALID_ARGS`) |
| `run_steps` (max 50, stop_on_error default true, images summarized) | `desktop_batch` is the counterpart (60000 ms budget, sequential non-atomic) — comparable, different schema |

### Agent-desktop has, coreuse lacks

- Query/state surface: `desktop_find` (role/name/value/text/native_id/states,
  first/last/nth/count), `desktop_get`, `desktop_is`, `list_surfaces` +
  `open_system_surface`, `list_windows`, window geometry suite
  (resize/move/minimize/maximize/restore), `desktop_focus` (element focus),
  skeleton/compact/root-drill snapshot shaping.
- Ref-action breadth: double/triple-click, clear, select (option), toggle/
  check/uncheck (state-verified), expand/collapse, scroll + scroll_to
  (semantic AX scroll incl. scrollbar AXValue/page steps), right-click
  semantic AXShowMenu route.
- Pointer/keyboard completeness (headed-gated): mouse_move/click/wheel at
  absolute coords, drag with drop_delay/wait_for_scope; key_down/up +
  mouse_down/up exist as tools but fail closed stateless (§3.4).
- Notifications suite (list/dismiss/dismiss-all/action with
  expected-app/title identity guards), clipboard suite
  (get/set/clear incl. image/file-url types via helper), `status`,
  `version`, `skills` (list/get/path — version-matched embedded guides),
  `session` lifecycle + trace show/export, cursor-overlay enable/disable
  (multi-agent cursors), `sandbox` suite (macOS VM provider:
  install/create/start/stop/status/list/rm/exec).
- Delivery contract: per-action `disposition.delivery/retry`, `effect`
  witness diffs, `steps_tried`, post-action verification scopes
  (`element_value` vs `application_commit`) — coreuse returns state
  snapshots instead of a formal disposition vocabulary.

### Where agent-desktop was still competitive in v3 (verified from JSONs)

All numbers re-parsed from `verify-v3/*.json` (recorded pass, medians):

- **Pass/wall context:** both 9/10. Totals: coreuse 49,431.07 ms / 64 calls
  vs agent-desktop 73,109 ms / 67 calls. Headline medians favour coreuse:
  snapshot 33.97 vs 550.9 ms, click 164.29 vs 599.1 ms, launch 500.10 vs
  1,397.2 ms, press 106.89 vs 196.4 ms, set_value 32.62 vs 120.6 ms,
  type 45.62 vs 112.2 ms.
- **Hover 78.3 vs 376.18 ms — competitive only as a fast refusal.**
  AD `desktop_hover` latencies = `[78.3]` (n=1, `ok:false`,
  `POLICY_DENIED`, "hover moves the pointer..."). Coreuse hover =
  `[365.33 (MATCH_AMBIGUOUS fail), 387.03 (ok)]`, median 376.18.
  AD is "faster" because it refuses instantly and does not hover at all;
  functionally coreuse wins this category outright (VERDICT_V3.md agrees).
- **Finder wall: AD wins.** AD Finder 2,475 ms / 7 calls (pass) vs coreuse
  3,049.44 ms / 5 calls (pass). AD route: `list_windows` (median 142.5 ms)
  + `window_id`-scoped snapshots after one 227.5 ms `AMBIGUOUS_TARGET`
  unscoped attempt; hover denial cost only 78.3 ms of the wall. AD's
  window-scoping discipline, not its speed per call, won this app.
- **Batch server-elapsed is competitive at the sub-step level.**
  AD `desktop_batch` calls: Calculator 1,481.4 ms wall for 4 ref clicks
  (`elapsed_ms=1398` server-side, 4/4 ok); Terminal 3,049.2 ms wall for
  28 per-char presses + Return (`elapsed_ms=2967`, 28/28 ok) after
  `ctrl+c`/`type`/`set-value` refusals — batch + `CGEventPostToPid`
  background presses did in one call what the semantic routes refused.
  Batch median 2,265.3 ms is just the mean of those two calls (n=2), so
  treat it as "two working batch routes", not a stable median. Whole-app
  walls still favour coreuse for both apps (Calculator 6,060.25 vs AD
  6,682; Terminal 5,300.40 vs AD 9,399).
- **Per-app AD wins worth noting:** Safari AD 7,114 ms vs coreuse
  7,978.75 ms (address `set-value` + Return avoided the `cmd+l` chord
  refusal entirely); System Settings AD passes (1,336 ms, read-only,
  177 nodes) where coreuse's new deny-list refuses launch
  (`SAFETY_DENIED_APP`, VERDICT transparency) — a policy/posture
  difference, not raw speed.
- **AD's structural losses in v3 trace to §3 mechanisms:** TextEdit wall
  23,622 ms inflated by `cmd+n` background-chord refusal (199.6 ms) +
  two ~5 s actionability-timeout clicks (5,083.5 + 4,983.2 ms, retry-safe);
  Reminders fail = semantic-delivery-unavailable `POLICY_DENIED` click
  (91.4 ms) then ancestor click `delivered_unverified` (430.0 ms,
  retry unsafe) — verification discipline working as designed, at the
  cost of the app. Load was heavy for both runs (loadavg ~15–30 in the
  JSONs), so absolute v2→v3 deltas are confounded; within-v3 gaps are the
  trustworthy comparison (VERDICT_V3.md load section).

## 5. Bottom line

Agent-desktop 1.4.0 is a stripped Rust native binary (AX/UIA/AT-SPI via a
`PlatformAdapter` core) wrapped by a Node postinstaller, exposing 75 MCP
tools over a strict headless-by-default contract: semantic delivery first,
actionability preflight + verified read-back on every action, physical
input solely behind `--headed`, stateless holds fail-closed, and a formal
`disposition.retry` safety vocabulary. Its costs are structural — fresh
3 s-budget AX walks, stability/identity preflight, inventory stabilization,
lease serialization — which is why v3 medians trail coreuse's cached,
poll-based fast paths on snapshot/click/launch, while its refusals return
in ~80–200 ms, its `window_id`-scoped Finder route won that app's wall,
and its server-side `batch` (1,398 ms / 4 clicks; 2,967 ms / 28 presses)
remains the efficient way to spend multiple semantic steps per call.

UNVERIFIED summary: exact ref-action poll interval; exact dangerous-chord
blocklist membership; whether the permission helper is a self-re-exec;
exact click-preflight budget constant behind the observed 5,002 ms
TextEdit timeout; full internal step ordering beyond the named mechanism
vocabulary in strings.
