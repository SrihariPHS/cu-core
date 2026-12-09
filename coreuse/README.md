# coreuse

A new macOS computer-use MCP server (stdio), reverse-engineered and rebuilt from
three parallel teardowns: the incumbent `munim-computer-use` (41 tools), opencode's
`browse` + built-in `browser` layers (26 + 44 tools), and a native macOS API design
pass. See [SYNTHESIS.md](SYNTHESIS.md) for the full evidence trail and the
munim → coreuse mapping. Raw teardowns live in `../coreuse-research/`.

**Stack:** Swift 6 (SwiftPM, macOS 14 deployment target) + AppKit/ApplicationServices
(accessibility tree) + CoreGraphics (synthetic input) + ScreenCaptureKit
(screenshots) — one universal (arm64 + x86_64) signed binary, no runtime deps.
Chosen over Go/Rust (toolchains absent on this Mac; cgo/FFI for every macOS API)
and Python+PyObjC (absent; TCC grants would bind to the interpreter).
Decision matrix: `../coreuse-research/macos/STACK_DECISION.md` (Swift 18 · Go 7 ·
Python 8 · Rust 8).

## Install

```sh
scripts/install.sh            # builds universal, signs (Developer ID if present, else ad-hoc), installs ~/.local/bin/coreuse
```

Already installed on this Mac at `~/.local/bin/coreuse`
(`Identifier=com.coreuse.server`, ad-hoc, hardened runtime, universal).

### Permissions (one-time, may need redo after resigning)

coreuse needs exactly two TCC grants — Accessibility (AX + event posting) and
Screen Recording (screenshots only). Check with the `check_permissions` tool.
Grants bind to the binary's code signature; ad-hoc rebuilds change the CDHash,
so re-grant after reinstalling a rebuilt binary if `check_permissions` goes false:

- System Settings → Privacy & Security → **Accessibility** → add `~/.local/bin/coreuse`
- System Settings → Privacy & Security → **Screen Recording** → add `~/.local/bin/coreuse`

No Automation/AppleEvents, Input Monitoring, Full Disk Access, or clipboard
access is requested or used.

### Register with opencode / any MCP host

```jsonc
// ~/.config/opencode/opencode.json  (mcp section)
"coreuse": { "type": "local", "command": ["/Users/srihari/.local/bin/coreuse"], "enabled": true }
```

(Not auto-registered by the installer — add the snippet yourself.)

## Tools (20)

Desktop (munim-compatible names/params where it matters):

| Tool | Notes |
|---|---|
| `check_permissions` | Accessibility + Screen Recording status, fix URLs |
| `list_apps` | pid, bundle_id, name, window_count, main_window_title |
| `list_displays` | index, frame/visible_frame (points), scale |
| `launch_app` | bundle_id/name/prefix/path; background-first, waits for first window; `activate:true` opts into front |
| `activate_app` | Foreground + keyboard focus |
| `get_app_state` | Flat AX snapshot; ephemeral `eXX` ids; interactive-only outline by default (`full=true` for all elements, `query` scans past the cap); 4s snapshot cache (`force_fresh=true` bypasses; invalidated by every mutating call); `detailed=true` adds frame/actions/enabled/focused/help (default walks are slim + parallel); `truncated` + `dropped_queued` counters; secure values redacted |
| `click` / `right_click` | AXPress/AXShowMenu first (background-safe), CGEvent-to-pid fallback; `click_count`; checkbox readback (`TOGGLE_UNCHANGED` error); destructive titles need `confirm:true`; **`match:{query,role?,index?}` resolves the target server-side from a fresh snapshot — one call instead of snapshot+click** (same `match` param on hover/drag/scroll/set_value/select_text/type_text; `to_match` for drag target) |
| `hover`, `drag`, `scroll` | Synthetic input to pid; drag accepts `from_x/to_x` munim aliases |
| `set_value` | AX replace (text/checkbox/slider); falls back to focus+select-all+type; secure fields refused |
| `select_text` | AX character range, or select-all |
| `type_text` | Unicode keystrokes into element/focused field; appends; `replace:true` = AX-set; secure refused; defaults to the session's working app (last snapshot), not frontmost; no forced activation unless `activate:true` |
| `press_key` | Named keys + chords (`cmd+shift+t`), `modifiers:[...]` array form, `keys:[...]` sequences in one call, numpad names, uppercase implies Shift; `cmd+q` needs `confirm:true`; defaults to the working app |
| `screenshot` | Display / app window / `window_id` via ScreenCaptureKit; PNG or JPEG; meta carries pixel size + display mapping |
| `zoom` | Region capture (`x0,y0,x1,y1` points), downscaled |
| `wait` | Bounded sleep (`seconds`/`ms`) |
| `run_steps` | ≤50 steps server-side, stop-on-error, `args` or `arguments` per step, top-level `return_state`/`state_query`; no nesting |

Deliberately **not** in v1 (see SYNTHESIS for rationale):

- `browser_*` (munim's Chrome-extension bridge / browse's real-Chrome coupling) —
  coreuse drives browser *windows* through the same desktop AX tools; a dedicated
  isolated-profile browser surface is the v2 roadmap item.
- `clipboard_read/write` — secret-leak surface; excluded by design.
- Vision OCR fallback elements, agent-cursor overlay, SkyLight private-API
  posting, perf suite (CPU/heap/trace) — v2 candidates.

## Interaction model

```
list_apps → get_app_state(app) → act by eXX id → get_app_state (verify)   [or return_state=true]
```

- **IDs expire on every snapshot** (per `session_id`). Stale use fails with
  `ELEMENT_STALE` (role fingerprint rechecked live) — never a silent wrong click.
- Every snapshot carries `snapshot_id` (`<pid>-<generation>`) + `generation`;
  action results echo them (browse/browser generation-stamp lesson).
- AX first, pixels second: `AXPress`/`AXValue` work on background apps without
  stealing focus or moving the user's pointer; CGEvent-to-pid is the fallback.
- Errors are data: tool failures return `isError:true` content with a machine
  code (`ELEMENT_STALE`, `SAFETY_DENIED_APP`, `PERMISSION_*`, …), never a crash.

## Background operation

coreuse is background-first (the `background-operation` PR): the frontmost
app never changes unless you call `activate_app` or pass `activate:true`.

- AX actions (`AXPress`, `AXValue`, `AXClose`, row selection) run on
  background apps directly.
- Shortcuts route through the app's **own menu items** (found by walking its
  menu bar by key-equivalent); Return/Escape use the focused element's
  confirm/cancel actions.
- Typing tries **AX caret insertion** first (verified by readback), then real
  keystrokes stamped with the target window number inside a
  **focus-without-raise window-key session** (SkyLight window-server records,
  the yabai/cu-core technique): the target window becomes key, the user's
  app stays in front, and key focus is handed back afterwards.
- Mouse events are window-stamped (`CGEventPostToPid` + window-under-pointer
  fields) so coordinate clicks land on the target window behind others.
- `close_window` verifies the window actually disappeared before reporting
  success — presses ignored in the background are honest errors, not false
  successes.

Independent background audits (20 apps, frontmost-invariance asserted per
call) in `../verify-bg2/` (16/20 fully background; the 3 steals found there since fixed — see `../BENCHMARKS.md`).

## Safety

Server-enforced (a prompt-injected client must not bypass):

- **Deny-list apps** for mutating tools: System Settings, Keychain Access,
  Passwords, 1Password/Bitwarden/Dashlane prefixes. Observation stays allowed.
  Extend via `~/.config/coreuse/deny.txt` (one bundle-id prefix per line, `#` comments).
  Override per call with `allow_denied_app:true` (audited).
- **Secure fields:** `type_text`/`set_value` refused (`SAFETY_SECURE_FIELD`);
  snapshot values redacted to `••••••`. Operator override for throwaway
  credentials only: `COREUSE_ALLOW_SECURE_FIELD_INPUT=1` (values still never logged).
- **Confirm gates:** `cmd+q`-family chords and destructive-titled elements
  (`delete/remove/erase/format/uninstall/…`) require `confirm:true`.
- **Audit log:** `~/.local/share/coreuse/audit.jsonl` (dir 0700, file 0600),
  redacted — typed/set text logged as lengths only, never content.

### Error codes agents will hit

| Code | Meaning | Next action |
|---|---|---|
| `ELEMENT_STALE` | id from an older snapshot, or element changed/vanished | fresh `get_app_state`, use new ids |
| `ELEMENT_NOT_FOUND` | match found nothing in a fresh snapshot | broaden query/role, or snapshot to inspect |
| `MATCH_AMBIGUOUS` | several equally good matches (details list candidates) | pass `match.index` |
| `SAFETY_DENIED_APP` | target is deny-listed (Settings/Keychain/password managers) | observation tools still work; `allow_denied_app:true` overrides (audited) |
| `SAFETY_CONFIRM_REQUIRED` | destructive title / quit chord needs confirmation | re-issue with `confirm:true` |
| `SAFETY_SECURE_FIELD` | typing/setting a password field refused | use a non-secure field; env override is for throwaway creds only |
| `PERMISSION_ACCESSIBILITY_REQUIRED` / `PERMISSION_SCREEN_RECORDING_REQUIRED` | TCC grant missing for this binary | grant in the settings URL in `details`, then retry |
| `APP_NOT_FOUND` / `APP_NOT_RUNNING` | no such running app (by the identifier kind used) | `list_apps` for exact ids, or `launch_app` |
| `WINDOW_NOT_FOUND` | bad `window_index`/`window_id` | snapshot lists windows with `index` + `window_id` |
| `ACTION_UNSUPPORTED` | element/route cannot do that (disabled, AX set rejected, close ignored) | try another route (match click, AX set, `activate:true` where offered) |
| `EVENT_NOT_DELIVERED` | key/typing events reached nothing (readback mismatch or no route) | re-snapshot, check focus/target, retry |
| `TOGGLE_UNCHANGED` | checkbox/radio state did not flip after press | re-snapshot and check before retrying (may have landed late) |
| `LAUNCH_STARTED` | `wait_seconds:0` fire-and-forget accepted, app not ready yet | poll `list_apps`/`get_app_state` |
| `INVALID_PARAMS` | missing/unknown key/field (messages name the accepted set) | fix params and retry |

## Configuration (env)

| Var | Default | Meaning |
|---|---|---|
| `COREUSE_AX_TIMEOUT` | `2.0` | AX messaging timeout (seconds) per element |
| `COREUSE_AX_WORKERS` | `8` | Parallel AX fetch workers per BFS level (1 = serial) |
| `COREUSE_WALK_TIMEOUT` | `6` | Snapshot walk wall-clock budget (seconds) |
| `COREUSE_ALLOW_SECURE_FIELD_INPUT` | unset | `1` allows typing into secure fields (throwaway creds only) |
| `COREUSE_NO_CURSOR` | unset | `1` disables the purple agent-cursor tag |
| `COREUSE_TIMING` | unset | `1` enables per-segment press timing logs on stderr (diagnostics) |

## Development

```sh
swift build -c release          # → .build/out/Products/Release/Coreuse (or .build/release/Coreuse)
scripts/install.sh              # universal build + sign + install + smoke
```

Layout: `Sources/Coreuse/` — `main.swift` (stdio loop), `MCPServer.swift`
(JSON-RPC), `Tools.swift` (registry/handlers), `Actions.swift` (click/type/…),
`AXClient.swift` (bounded BFS AX walk + element store), `EventPoster.swift`
(CGEvent), `KeyCodes.swift` (pure chord parser), `AppLifecycle.swift`
(NSWorkspace), `Screenshotter.swift` (SCScreenshotManager, 14.0 API surface),
`Safety.swift` (deny-list/confirm/audit), `Models.swift` (errors/session state),
`Background.swift` (SkyLight focus-without-raise window-key sessions + purple agent cursor).

## Benchmarks

Canonical measured comparisons live in [`../BENCHMARKS.md`](../BENCHMARKS.md):
proper warm-protocol three-way test (aside/coreuse/agent-desktop), the
coreuse-vs-agent-desktop re-audit after the speed fixes, micro-benchmarks,
the background audit, methodology/caveats, charts, and filmed runs.
Generated from the committed result JSONs by `../bench/make_benchmarks.py`.
## Verification (this Mac, 2026-12-09)

- `swift build -c release` clean; universal lipo (x86_64+arm64, 911 KB).
- MCP smoke: initialize, tools/list = 20, clean EOF exit.
- Live AX: Finder snapshot walked; Calculator launched by name-prefix (`calc`),
  background, "7" button pressed via `ax-press`, display readback `7`, quit via
  confirmed `cmd+q`; `run_steps` with munim-style `args` + `return_state` verified.
- Screenshots: display PNG (1920×1080) + region zoom PNG captured for real.
- Guards: stale id → `ELEMENT_STALE`; `cmd+q` unconfirmed → `SAFETY_CONFIRM_REQUIRED`;
  `modifiers:["cmd"]` form also gated; unknown key → `INVALID_PARAMS` with hint.
- Installed binary re-smoked from `~/.local/bin/coreuse` (tools/list, list_apps,
  get_app_state, check_permissions all green).
