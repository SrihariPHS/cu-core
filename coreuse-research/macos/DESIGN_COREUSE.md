# coreuse v1 — macOS native design

**Server:** `coreuse` — a NEW macOS computer-use MCP server, stdio transport.
**Scope of this doc:** architecture, permission model, AX/CGEvent/ScreenCaptureKit
mechanics, MCP tool spec, threading, module layout, safety, build/sign/install.
Stack justification is in `STACK_DECISION.md` (same folder). Chosen stack there:
**Swift 6 + AppKit/ApplicationServices (AX) + CoreGraphics (CGEvent) +
ScreenCaptureKit, as a single signed CLI binary over MCP stdio.**

Verified baseline for every claim below (this Mac, darwin arm64):
macOS 26.6.2 (25G83), Xcode 27.2 at `/Applications/Xcode.app` (`xcode-select -p`
→ `/Applications/Xcode.app/Contents/Developer`), SDK `MacOSX27.2.sdk`,
`swift`/`swiftc` Apple Swift 6.4.2 target `arm64-apple-macosx26.0`, clang 21.
Live probes (ad-hoc `swiftc` binaries in `/tmp/coreuse-probe/`) confirmed:
`AXIsProcessTrusted() == true`, `NSWorkspace.runningApplications` enumerated,
and a real AX walk of Terminal returned 2 windows + children with
`AXPress` actions. See `STACK_DECISION.md` §Evidence for exact commands.

---

## 1. Architecture at a glance

```
MCP client (T3 Code / any MCP host)
        │  stdio, newline-delimited JSON-RPC 2.0 (stdout = protocol ONLY)
        ▼
┌───────────────────────────────────────────────────────────────┐
│ coreuse (Swift CLI binary, ~/.local/bin/coreuse)              │
│                                                               │
│  MCPServer ── decode → dispatch → encode                      │
│      │                                                        │
│  ToolHandlers (list_apps, get_app_state, click, type, ...)    │
│      │                                                        │
│  ┌───┴────────┬──────────────┬───────────────┬────────────┐   │
│  AXClient    CGEventPoster  Screenshotter  AppLifecycle  │   │
│  (AXUIElement) (keyboard/   (SCScreenshot-  (NSWorkspace/ │   │
│               mouse fallback) Manager)      NSRunningApp) │   │
│      │                                                        │
│  ElementStore (per-session id→AXUIElement map + snapshot)     │
│  SafetyGate (deny-list, secure-field check, confirm)         │
│  AuditLog (JSONL, ~/.local/share/coreuse/audit.jsonl)         │
└───────────────────────────────────────────────────────────────┘
        │                │                │
        ▼                ▼                ▼
   target apps via   synthetic events  ScreenCaptureKit
   Accessibility API to pid / HID      (Screen Recording perm)
```

Design rules (non-negotiable):

1. **stdout is protocol, stderr is logs.** Any stray `print` to stdout
   corrupts JSON-RPC framing. All diagnostics → stderr, structured.
2. **AX first, pixels second.** Prefer semantic AX actions (`AXPress`,
   `AXValue` set) — they work on background/unfocused apps, are idempotent,
   and don't steal focus or move the user's cursor. CGEvent coordinate
   fallback only when AX can't do it.
3. **No clipboard, no AppleScript, no shell tool in v1.** No
   `NSPasteboard` reads/writes (secret leakage), no `NSAppleEventManager`
   (avoids the Automation TCC prompt entirely), no arbitrary command exec.
4. **Every element id is session-scoped and snapshot-scoped.** Ids die on
   the next `get_app_state` for that app (see §6). Stale use is an error,
   never a silent wrong-click.
5. **Fail closed on permissions and safety checks** with structured,
   machine-readable errors the agent can act on.

## 2. Permission model (TCC)

coreuse needs exactly **two** TCC grants. Everything else is denied by
*not asking*.

### 2.1 Accessibility — required for AX + event posting

- Check: `AXIsProcessTrusted()` (ApplicationServices/HIServices).
- Prompt: `AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt: true])`
  triggers the system prompt once per code signature / bundle id.
- Gates: `get_app_state`, `click` (AX path *and* CGEvent path — posting
  synthetic events also requires Accessibility trust), `set_value`,
  `type`, `press_key`.
- Failure error: `PERMISSION_ACCESSIBILITY_REQUIRED` with
  `details.settings_url = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"`
  and the binary's path/bundle id so the user can grant the *right* entry.
- **Identity caveat (verified risk):** TCC binds the grant to the code
  signature (TeamID + bundle id / CDHash for ad-hoc). This Mac currently has
  **0 valid codesigning identities** (`security find-identity -v -p
  codesigning` → 0), so local builds are ad-hoc (`--sign -`) and *each
  rebuild changes the CDHash → Accessibility grant is lost and must be
  re-granted.* The ad-hoc probe binary happened to report trusted=true, but
  that does not survive rebuilds. Mitigation: stable bundle id
  (`com.coreuse.server` in an embedded Info.plist — see §11) and, for any
  durable install, a Developer ID signature (precedent: the incumbent
  `munim-computer-use` is Developer ID `Sheehan Munim (6T5J6U2UVT)`,
  hardened runtime 14.0, universal binary). v1 must document the re-grant
  step on every ad-hoc rebuild (see §12).

### 2.2 Screen Recording — required only for `screenshot`

- Preflight: `CGPreflightScreenCaptureAccess()`; request:
  `CGRequestScreenCaptureAccess()` (CoreGraphics, macOS 11+). ScreenCaptureKit
  itself surfaces `SCError` / shareable-content errors when untrusted.
- Gates: `screenshot` only. All AX tools work without it — the agent can
  operate blind (tree-only) until the user grants capture. This separation
  is deliberate: many AX-only flows never need pixels.
- Failure error: `PERMISSION_SCREEN_RECORDING_REQUIRED` (same settings-url
  pattern, `Privacy_ScreenCapture`).
- Note: on macOS 15+ the grant may also require the app to be running;
  first `screenshot` call after grant may need a retry. The handler should
  attempt once, and on `SCStreamError`/`-3812`-style failures return the
  structured error (no silent retry loop).

### 2.3 Explicitly NOT requested in v1

| TCC service | Requested? | Why |
|---|---|---|
| Automation / AppleEvents | **No** | v1 never sends AppleEvents; no AppleScript tool. Avoids per-target-app prompts. |
| Input Monitoring | **No** | That's for *listening* to events. Posting via `CGEventPostToPid` needs Accessibility, not Input Monitoring. |
| Full Disk Access | **No** | No file reads outside audit log (own dir) and app bundles (world-readable). |
| Microphone / Camera / Notifications | **No** | Out of scope. |
| Clipboard | **No tool, no access** | `get_clipboard`/`set_clipboard` are excluded from v1 entirely (secrets risk). If a future version adds them, gate behind an explicit `--allow-clipboard` server flag, never per-call. |

## 3. App lifecycle + window listing

### 3.1 Listing running apps — `list_apps`

Source: `NSWorkspace.shared.runningApplications` (AppKit). Filter
`activationPolicy == .regular` by default; `include_background: true`
returns `.accessory`/`.prohibited` too (launch agents mostly noise — keep
default off). For each app return:

```json
{ "pid": 503, "bundle_id": "com.apple.Safari", "name": "Safari",
  "is_active": true, "is_hidden": false, "activation_policy": "regular" }
```

- `bundle_id` may be nil for some system/helper processes → fall back to
  `name`+`pid`; never crash on nil.
- `is_active` = `NSWorkspace.shared.frontmostApplication?.processIdentifier`.
- Sorted: active first, then name. Cap at 200.

### 3.2 Activating / launching — `activate_app`

- **Activate:** find `NSRunningApplication` by `bundle_id` (preferred) or
  `pid` or exact `name`; call
  `app.activate(options: [.activateAllWindows])` (`activateWithOptions:`).
  Returns once requested; optionally `wait_ms` (default 250) poll until
  `isActive` or timeout. Keyboard/`type` flows depend on this (CGEvent to
  pid still usually wants the app frontmost to receive key focus).
- **Launch if not running:** resolve bundle id → app URL via
  `NSWorkspace.shared.urlForApplication(withBundleIdentifier:)` (or
  `URLsForApplications(withBundleIdentifier:)`), then
  `NSWorkspace.shared.openApplication(at:configuration:completionHandler:)`
  (macOS 10.15+; the old `launchApplication*` APIs are deprecated since
  11.0 — verified in NSWorkspace.h — do not use). Bridge the completion
  handler to async; wait for PID with timeout (default 10s, configurable
  `launch_timeout_ms`).
- **Never** launch by shell (`open -a` via Process) — LaunchServices via
  NSWorkspace is the sanctioned path and respects per-app TCC/LS policies.
- Error if bundle id unknown: `APP_NOT_FOUND` with the queried id.

### 3.3 Window listing

Two sources, merged:

1. **AX windows (per app):** `AXUIElementCopyAttributeValue(app,
   kAXWindowsAttribute)` → each window's `kAXTitleAttribute`,
   `kAXPositionAttribute`, `kAXSizeAttribute`, `kAXMainAttribute`,
   `kAXFocusedAttribute`. Authoritative for the foreground app and for
   AX-capable apps.
2. **CGWindowList (system-wide):** `CGWindowListCopyWindowInfo(
   [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)` →
   `kCGWindowNumber`, `kCGWindowOwnerPID`, `kCGWindowBounds`, `kCGWindowName`,
   `kCGWindowLayer`. Authoritative for window *IDs*, which ScreenCaptureKit
   needs (`SCContentFilter(desktopIndependentWindow:)`). Note: this is the
   *listing* API — it is **not** deprecated. Only the *image* API is (§8).

Window-ID ↔ AX-window association is by (pid, title, approximate frame)
best-effort. `get_app_state` returns windows with `window_id` when the
match succeeds, else `null` — never guess.

## 4. Threading & concurrency model

Swift 6 strict concurrency + AppKit/AX/C-API reality:

- **MainActor — the only place AppKit objects are touched.**
  `NSWorkspace`, `NSRunningApplication` mutation, pasteboard (unused),
  and `CGEvent` posting all run on the main queue. macOS GUI APIs are
  main-thread-affine; violating this causes intermittent hangs/crashes
  that are nearly impossible to debug from an MCP transcript.
- **MCP read loop — off-main.** stdin reading (newline JSON) runs on a
  background queue/thread with a blocking `FileHandle.readLine`-style
  reader. Each decoded request is hopped to the MainActor for handling,
  then the response is written to stdout from a single serialized writer
  (guard with a lock/actor so concurrent `run_steps` sub-steps can't
  interleave frames).
- **AX walks — serialized per session, time-boxed.** AX calls are
  synchronous IPC to the target process and *can block for seconds* on a
  wedged app. Mitigations:
  - `AXUIElementSetMessagingTimeout(element, 2.0)` (seconds) on every
    element (app root minimum) so a hung target fails fast with
    `AXError.cannotComplete` instead of hanging the server.
  - Walk on a dedicated serial queue per MCP session (never two walks of
    the same app concurrently — AXUIElementRefs are not thread-safe to
    mutate concurrently without care).
  - Walk budget: max depth 12, max elements 2000 (configurable via
    `max_elements` param, hard cap 10000). Truncation is reported in the
    response (`truncated: true`), never silent.
  - `@preconcurrency` + a small non-Sendable wrapper struct around
    `AXUIElement` with documented confinement (created on main/AX queue,
    used only there) rather than fighting the checker with `unsafe`.
- **ScreenCaptureKit — async completion bridged with
  `withCheckedContinuation`.** `SCScreenshotManager.captureImage(...)`
  completion handler → resume continuation on main. Shareable-content
  fetch (`SCShareableContent.getShareableContent()`) is likewise async.
  A `screenshot` call must not block the MCP loop while waiting on the
  window server; the continuation suspends the handler task only.
- **One `run_steps` at a time per session.** Steps execute sequentially
  on the session's queue. Different MCP connections (separate processes
  or separate `session_id`s, §9) are independent; there is no cross-session
  locking in v1 (two agents driving the same Mac simultaneously is a
  documented footgun, mitigated only by the audit log making it visible).

## 5. MCP protocol (stdio JSON-RPC)

Transport: **stdio, newline-delimited JSON-RPC 2.0** (the MCP stdio
framing — *not* LSP's Content-Length headers). One JSON object per line,
both directions. UTF-8.

Lifecycle implemented in v1:

| Method | Handling |
|---|---|
| `initialize` | Reply `{protocolVersion, capabilities:{tools:{}}, serverInfo:{name:"coreuse", version}}`. Negotiate: echo client's `protocolVersion` if supported, else our latest. |
| `notifications/initialized` | No-op (absorb). |
| `ping` | Reply `{}`. |
| `tools/list` | Reply all v1 tools with `inputSchema` (JSON Schema) + description. |
| `tools/call` | Dispatch to handler → `content` array (text and/or image blocks). Errors: protocol errors as JSON-RPC errors (`-32700` parse, `-32601` unknown method, `-32602` invalid params); tool *execution* errors as `isError:true` content with structured code (see §10) — matching MCP convention so hosts surface them readably. |
| anything else | `-32601` Method not found. |

Server rules:

- Logs → stderr only, prefixed `[coreuse]`, never stdout.
- Unknown/extra fields in params: ignore, don't reject (forward-compat).
- `tools/call` params: `{name, arguments}`. `arguments` validated against
  per-tool schema-lite checks (required fields, types) → `-32602` on
  mismatch, not a crash.
- Cancel notifications (`notifications/cancelled`): best-effort — if a
  handler is mid-AX-walk it finishes the current element call (bounded by
  the 2s messaging timeout) then drops the result. No preemption of
  in-flight CGEvent posts (they're instantaneous).

## 6. AX tree walk → element ids

`get_app_state` performs a **bounded breadth-first walk** of the target
app's AX tree starting at `AXUIElementCreateApplication(pid)`:

- **Root attributes:** `kAXWindowsAttribute` on the app element; each
  window is a subtree root. Use `kAXChildrenAttribute` (fallback
  `kAXChildrenInNavigationOrderAttribute` when the former is empty —
  some Electron/Chromium trees only populate the latter reliably).
- **Per element, collect:** role (`kAXRoleAttribute`, keep verbatim e.g.
  `AXButton`), subrole (`kAXSubroleAttribute`), title (`kAXTitleAttribute`),
  description (`kAXDescriptionAttribute`), value display (`kAXValueAttribute`
  stringified, **redacted for secure fields**, §10), help (`kAXHelpAttribute`, truncate),
  `kAXIdentifierAttribute` if present, enabled (`kAXEnabledAttribute`, default true-when-absent),
  focused (`kAXFocusedAttribute`), frame (`kAXPositionAttribute` +
  `kAXSizeAttribute` → `{x,y,w,h}`), and **action names**
  (`AXUIElementCopyActionNames` → subset of `AXPress`, `AXShowMenu`,
  `AXIncrement`, `AXDecrement`, `AXConfirm`, `AXCancel`, `AXRaise`, …).
- **Skip:** elements with no role and no title/value and no actions and
  zero size are still counted in parity with other agents? — No: prune
  *pure layout* nodes only when `prune_layout:true` param (default false,
  so transcripts stay comparable). Default walk returns everything within
  budget, marked with depth.

### 6.1 Element id scheme ("stable-ish")

AX has no durable element identity. Ids are **opaque, session-scoped
tokens into a snapshot**, designed to be *re-findable* not *eternal*:

```
id = "e" + N            // N = per-snapshot sequence (0-based, walk order)
snapshot_id = "<pid>-<generation>"   // generation increments per get_app_state
```

Plus a **match key** stored server-side per id and echoed in a debug
field: `(role, subrole, title, identifier, frameRounded, childIndexPath)`.
Clients may pass a *match hint* (`{role, title}`) instead of an id in
`click`/`set_value` (see §7) — the server resolves it against the current
snapshot. This is the standard escape hatch when ids go stale between
snapshot and action (the common case: app re-renders).

Rules:

- `get_app_state` **replaces** the session's snapshot for that pid:
  old ids for that pid → `ELEMENT_STALE` error on use.
- Server stores `id → AXUIElementRef` (retained CFTypeRef) + frame +
  actions + match key, in the per-session `ElementStore`.
- Frames go stale the moment the window moves; `click` with an element
  id re-reads `kAXPosition/kAXSize` live before falling back to
  coordinates (cheap, one IPC), and if the element is gone → stale error.
- Never expose raw pointers, pid+pointer combos, or anything reusable
  across processes/sessions.

### 6.2 Output shape (compact but complete)

```json
{
  "pid": 497, "bundle_id": "com.apple.Terminal", "snapshot_id": "497-3",
  "active": true, "truncated": false, "element_count": 142,
  "windows": [{"title": "srihari — zsh", "window_id": 1234,
               "frame": {"x":120,"y":80,"w":900,"h":600}, "elements": [...]}],
  "tree_flat": true
}
```

Flat list with `depth` + `parent_id` fields (cheaper for LLMs than nested
JSON, mirrors the incumbent server's "structured tree with element ids"
ergonomics described in this machine's AGENTS.md). Text values truncated
at 200 chars per field with `…` marker; total payload soft-capped
(`max_elements`).

## 7. Actions: AX first, CGEvent fallback

Resolution order for every element-targeted tool:

```
resolve id (ElementStore) ── ok ──► live re-read attrs ──► act via AX
        │ miss/stale                     │ act unsupported
        ▼                                ▼
resolve match hint {role,title,…}   CGEvent coordinate fallback
against current snapshot            (frame center, §7.3)
        │ miss
        ▼
ELEMENT_NOT_FOUND (with nearest-match suggestions: same-role elements)
```

### 7.1 `click` (element id, match hint, or x/y)

1. If element supports `AXPress` → `AXUIElementPerformAction(el, kAXPressAction)`.
   Background-safe, no focus theft. (Verified live: Terminal buttons
   advertise `AXPress`.)
2. Else if `AXShowMenu` requested (`button:"right"`) → `kAXShowMenuAction`.
3. Else coordinate fallback: center of *live* frame →
   `CGEventCreateMouseEvent` down+up, `CGEventPostToPid(pid, …)` when pid
   known (preferred — targets the app even if unfocused; `CGEventPost`
   to the HID tap is deprecated in favour of `CGEventPostToPid`, verified
   in CGEvent.h). `CGEventPostToPid` accepted on newer SDKs; fall back to
   `CGEventPost(.cghidEventTap)` if the pid post returns no-op on the
   target macOS (document per-OS behaviour in testing).
   - **Coordinate space:** AX frames are in *top-left-origin, points,
     primary-display-relative* space. CGEvent mouse locations use the
     same top-left screen space. Multi-display: AX already reports
     absolute positions across displays (can be negative x/y) — pass
     through unchanged; do **not** flip Y (that's an NSView/CGContext
     concern, not AX→CGEvent). Verify one multi-monitor case in QA.
   - Retina: AX/`CGEvent` both operate in *points*, not pixels — no
     scaling math needed for clicks. Screenshots are pixels (§8) and
     must say so.

### 7.2 `set_value` (text fields, checkboxes, sliders, steppers)

Prefer `AXUIElementSetAttributeValue(el, kAXValueAttribute, value)`:

- Text (`AXTextField`/`AXTextArea`/`AXSearchField`/`AXComboBox`):
  string value. Then optionally `AXConfirm` if `submit:true`.
- Checkbox (`AXCheckBox`): value `1`/`0` (NSNumber bool/int per target;
  try NSNumber(1), fall back to `"1"`-as-CFString only if API errors).
- Slider/stem (`AXSlider`, `AXIncrement`-capable): numeric 0.0–1.0
  normalized or absolute per `kAXMinValue/kAXMaxValue` if present.
  If AX set fails → steppers: repeated `AXIncrement`/`AXDecrement`
  (bounded, `max_steps` param default 100) then re-read to verify.
- If the element doesn't support value-set → focus it
  (`AXUIElementSetAttributeValue(kAXFocusedAttribute, true)`) and fall
  back to `type` (§7.4) into the focused field. Report `via:"ax"|"focused-type"`.

Secure fields (`kAXSubroleAttribute == kAXSecureTextFieldSubrole` or role
description indicating secure): **refuse** `set_value`/`type` with
`SAFETY_SECURE_FIELD` (§10). Values are never echoed in responses/logs.

### 7.3 `press_key`

Parse `key` strings: single chars (`"a"`, `"1"`), named keys (`"Return"`,
`"Escape"`, `"Tab"`, `"space"`, `"Delete"`, arrows `Up/Down/Left/Right`,
F1–F12), and chords (`"cmd+a"`, `"cmd+shift+t"`, `"ctrl+alt+delete"` —
aliases `command/control/option/alt/shift/super→cmd`).

Mechanics (CoreGraphics, verified in SDK headers):

- Virtual keycode from a static table (kVK_* constants /
  `CGKeyCode` values: `kVK_Return=36`, `kVK_Escape=53`, `kVK_A=0`, …).
  Named-key table is part of the spec surface — include it in source as
  data, unit-testable.
- Modifiers → `CGEventFlags`: `.maskCommand`, `.maskControl`,
  `.maskAlternate`, `.maskShift` (set on *both* down and up events).
- Sequence: key-down event (`CGEvent(keyboardEventSource:virtualKey:keyDown:true)`)
  with flags, then key-up with flags cleared appropriately, posted via
  `CGEventPostToPid(pid)` (target app) or HID tap when no pid/focused-app
  context. Small (~10ms) down/up separation so apps register the press.
- For **unicode text** (not `press_key`): `CGEvent.keyboardSetUnicodeString(stringLength:unicodeString:)`
  on a vk=0 event — verified working in probe (Swift spelling; the C
  `CGEventKeyboardSetUnicodeString` is obsoleted in Swift 3+).
  Chunk long strings (≤32 UTF-16 units per event, matching common
  practice) and post sequentially. Prefer AX value-set (§7.2) when a
  field is resolvable — unicode events are layout-independent but some
  apps (terminals with secure entry, password fields, remote-desktop
  views) swallow or mangle synthetic unicode; AX set bypasses the input
  method entirely.

### 7.4 `type` (text entry)

1. If `element_id`/hint given and element is value-settable → `set_value` path.
2. Else ensure target app active (auto-activate if `activate:true`, default true
   for `type` — typing into a background app is the #1 silent-failure mode),
   focus the element (`kAXFocusedAttribute=true`) if given.
3. Post unicode events (§7.3) to pid. `submit:true` appends Return press.
4. **Never** type into a secure field (check focused element subrole when
   resolvable; when not resolvable, the *caller* asserts
   `allow_secure:false` default — see §10).

## 8. Screenshots — ScreenCaptureKit only

**`CGWindowListCreateImage` is dead for this purpose:** header-verified
`SCREEN_CAPTURE_OBSOLETE(10.5, 14.0, 15.0)` in `CGWindow.h` (may return
null/blank since macOS 15). Do not implement it even as fallback. The
listing API (`CGWindowListCopyWindowInfo`) remains fine (§3.3).

v1 uses **`SCScreenshotManager`** (ScreenCaptureKit, macOS 14.0+):

```
content = try await SCShareableContent.getShareableContent()
filter  = SCContentFilter(desktopIndependentWindow: scWindow)   // per-window
       or SCContentFilter(display: scDisplay, excludingWindows: [])  // full display
config  = SCStreamConfiguration(); width/height = pixel size or scaled
image   = try await SCScreenshotManager.captureImage(contentFilter:filter, configuration:config)
```

- Availability: `captureImage(contentFilter:configuration:completionHandler:)`
  is macOS **14.0+** (verified in SCScreenshotManager.h). The convenience
  `captureImage(in:)` (rect capture) is 15.2+ and `captureScreenshot(...)`
  is 26.0+ — **target the 14.0 API surface** for portability; optionally
  use `captureImage(in:)` behind `if #available(macOS 15.2, *)` for
  element-region crops in v1.1. Deployment target: **macOS 14.0**.
- Window selection: match `window_id` (from §3.3) against
  `content.windows` (`SCWindow.windowID`); display = main display or the
  display containing the window/point (`content.displays`).
- Exclusions: always exclude coreuse itself and (default) the T3/host app
  if identifiable — prevents screenshot-of-screenshot feedback loops.
  `excludingApplications` param for callers.
- Encode: `CGImage` → PNG via `CGImageDestination` (ImageIO) or
  `NSBitmapImageRep.pngRepresentation` → base64. Return MCP image block
  `{type:"image", data:"<base64>", mimeType:"image/png"}` plus a text
  block with dimensions/scale. `max_dimension` param (default 1920)
  downscales via `SCStreamConfiguration.width/height` (window server
  scales — cheaper than CPU resampling). State `pixel_width/height` and
  `point_width/height` + `scale_factor` in the text block so coordinate
  math is unambiguous (AX/CGEvent = points, screenshot = pixels).
- Secure-content redaction: if the captured window contains a secure
  text field (from last snapshot), still return the image (it's the
  user's own screen) but the audit log records `screenshot` + window
  title only, never pixel-derived secrets (there is no OCR in v1).

## 9. Sessions & `run_steps`

### 9.1 Session isolation

- `session_id` (string, optional on every tool): isolates the
  `ElementStore`, focused-app cache, and audit correlation id.
  Default: `"default"` (single-agent use). Distinct tasks/agents pass
  distinct ids (e.g. task slug) per the brief's "session_id per task".
- Implementation: `[sessionID: SessionState]` dictionary on the MainActor;
  `SessionState = { ElementStore, generation, lastPid }`. Created lazily,
  never freed in v1 (idle-timeout eviction is v1.1; process lifetime is
  the MCP connection lifetime anyway).
- Audit lines include `session_id` (§10).

### 9.2 `run_steps` philosophy

A **macro tool**: `{steps: [{tool, arguments}, …], stop_on_error:true,
session_id?}` executes tools server-side in order, one MCP round-trip,
returning per-step `{index, tool, ok, result?|error?}`. Rules:

- Steps are the *same* validated tool handlers (no privileged path —
  safety gates apply per step identically).
- **Sequential, stop-on-first-error by default** (`stop_on_error:false`
  continues and reports all). Max 50 steps (hard cap), no branching,
  no loops, no variables in v1 (deterministic replay > expressiveness;
  clients that need control flow should call tools individually).
- Typical use: `[activate_app, get_app_state, click(e5), type(...)]` —
  saves 3 round-trips and keeps element ids coherent within one snapshot
  generation. Screenshots inside steps are allowed but discouraged
  (token cost compounds silently) — document, don't forbid.
- Response includes final `snapshot_id` if a `get_app_state` ran.

## 10. Safety interlocks & audit

Server-enforced, not client-honoured (a prompt-injected client must not
be able to bypass):

1. **Deny-list apps** (config file `~/.config/coreuse/deny.txt`, one
   bundle id per line, plus compiled-in defaults): default deny for
   *destructive/keyboard* tools (`type`, `press_key`, `click`,
   `set_value`) on: `com.apple.systempreferences` (System Settings —
   drive-by permission changes), `com.apple.keychainaccess`,
   `com.agilebits.onepassword*`, `com.bitwarden.*`,
   `com.dashlane.*` (password managers), and any app matching
   `*bank*`/`*wallet*`? — keep the list small, explicit, and documented;
   over-broad patterns cause false refusals that teach users to disable
   the feature. `list_apps`/`get_app_state`/`screenshot` remain allowed
   on denied apps (observation ≠ interaction). Override:
   `allow_denied_app:true` per call (audited loudly).
2. **Secure fields:** refuse `type`/`set_value` targeting or focused on
   an `AXSecureTextField` (`SAFETY_SECURE_FIELD`). `get_app_state`
   redacts secure values to `"••••••"` (length-preserving? No —
   fixed mask, length is information too).
3. **Irreversible-action confirm:** tools accept `confirm:false` by
   default semantics — specific destructive patterns require
   `confirm:true`: `press_key` chords containing `cmd+q` (quit),
   `cmd+backspace` combos are too fuzzy — so: `cmd+q`, `ctrl+cmd+q`
   (lock), and `click` on elements whose title matches
   `^(delete|remove|erase|format|uninstall|empty trash)` (case-insensitive)
   require `confirm:true`, else `SAFETY_CONFIRM_REQUIRED` echoing the
   matched pattern. This is a speed-bump against fat-finger/injected
   calls, not a proof of intent — say so in docs.
4. **URL deny-list:** v1 has no `open_url` tool, so N/A; if added later,
   deny `file://` writes and credential-in-URL patterns server-side.
5. **Audit log:** append-only JSONL at
   `~/.local/share/coreuse/audit.jsonl` (dir created 0700, file 0600).
   Per call: `{ts, session_id, tool, pid?, bundle_id?, element_id?,
   args_summary, result:"ok"|error_code, ms}`. **Redaction:** `type` logs
   `{chars:N}` only; `set_value` logs `{value_chars:N}`; screenshots log
   `{window_id, w, h}`; keys logged as-is except never the *text* of a
   password field (refused before logging values anyway). Rotation:
   none in v1 (document `logrotate`-ability; file is append-only so
   rotation is safe).
6. **Rate sanity:** `run_steps` cap (§9.2) is the only throughput limit
   in v1; AX messaging timeout (§4) is the hang guard.

Error vocabulary (tool-level, `content[].text` JSON + `isError:true`):

`PERMISSION_ACCESSIBILITY_REQUIRED`, `PERMISSION_SCREEN_RECORDING_REQUIRED`,
`APP_NOT_FOUND`, `APP_NOT_RUNNING`, `ELEMENT_NOT_FOUND`,
`ELEMENT_STALE`, `ACTION_UNSUPPORTED`, `SAFETY_SECURE_FIELD`,
`SAFETY_DENIED_APP`, `SAFETY_CONFIRM_REQUIRED`, `INVALID_PARAMS`,
`TIMEOUT` (AX ack/screenshot), `INTERNAL`.

## 11. Module / file layout (for the implementer)

SwiftPM package, single executable target (plus tests):

```
coreuse/
  Package.swift                  // swift-tools 6.0, platforms [.macOS(.v14)]
  Sources/Coreuse/
    main.swift                   // entry: notifications, runloop, wire MCPServer
    MCPServer.swift              // stdio NDJSON framing, JSON-RPC dispatch
    Tools.swift                  // tool schemas + handlers (thin)
    Models.swift                 // AppInfo, ElementSnapshot, Frame, errors
    ElementStore.swift           // per-session id→AXUIElement map, match keys
    AXClient.swift               // walk, attrs, actions, timeouts (@preconcurrency)
    EventPoster.swift            // CGEvent mouse/keyboard/unicode, keycode table
    KeyCodes.swift               // vk table + chord parser (pure, testable)
    Screenshotter.swift          // SCShareableContent + SCScreenshotManager
    AppLifecycle.swift           // NSWorkspace list/activate/launch (MainActor)
    WindowList.swift             // CGWindowListCopyWindowInfo merge w/ AX
    Permissions.swift            // AX trusted + ScreenCapture preflight/request
    Safety.swift                 // deny-list, secure-field, confirm patterns
    AuditLog.swift               // JSONL append, redaction helpers
    Info.plist (embedded)        // bundle id for TCC stability (see §12)
  Tests/CoreuseTests/
    KeyChordTests.swift          // parser + vk table
    ElementStoreTests.swift      // id/snapshot invalidation (mock AX layer)
    SafetyTests.swift            // deny/confirm/redact rules
  coreuse.entitlements           // hardened runtime opts (see §12)
```

Boundary discipline: `KeyCodes`, chord parsing, safety pattern-matching,
and redaction are **pure functions of value types** (unit-testable without
GUI). AX/CGEvent/SCKit calls sit behind the three client structs;
handlers never call C APIs directly.

## 12. Build, sign, notarize, install

Targets the incumbent's proven shape (`~/.local/bin/munim-computer-use`,
2.8 MB universal, Developer ID, runtime 14.0) while fixing its one
visible wart (`spctl`: "rejected — does not seem to be an app", because a
bare CLI binary isn't a `.app`).

### 12.1 Build

```sh
swift build -c release            # → .build/release/Coreuse (arm64)
# universal (match munim precedent; host is arm64, x86_64 for completeness):
swift build -c release --arch arm64 --arch x86_64   # or lipo -create
```

Deployment target **macOS 14.0** (`Package.swift` platforms +
`MACOSX_DEPLOYMENT_TARGET=14.0`) — floor set by `SCScreenshotManager`
(14.0). This host runs 26.6.2; SDK is 27.2 — do not use 26-only
`captureScreenshot` APIs in v1.

### 12.2 Bundle id / Info.plist for TCC stability

A bare binary has no Info.plist (`munim`: "Info.plist=not bound").
TCC still works (grant keyed to audit token + code signature), but
usage-description strings and a stable bundle identity require an
Info.plist. v1 approach: embed a minimal Info.plist in the binary via
linker section **or** (simpler, recommended) ship a tiny app bundle:

```
~/.local/bin/coreuse                      ← MCP entrypoint (the binary)
~/Library/Application Support/coreuse/    ← audit/config (NOT bundle resources)
```

with the binary signed with **stable identifier** `com.coreuse.server`
(`codesign --identifier com.coreuse.server`). If the parent prefers a
real bundle later: `Coreuse.app/Contents/MacOS/coreuse` + `Info.plist`
(`CFBundleIdentifier com.coreuse.server`,
`NSAppleEventsUsageDescription` present-but-unused is *worse* than
absent — don't add it since we never send AppleEvents), and a launcher
script/`~/.local/bin/coreuse` symlink to it. MCP hosts launch by path
either way.

### 12.3 Signing

```sh
codesign --force --options runtime --timestamp \
  --identifier com.coreuse.server \
  --entitlements coreuse.entitlements \
  --sign "Developer ID Application: <Name> (<TEAMID>)" \
  ~/.local/bin/coreuse
```

Entitlements (minimal): hardened runtime with
`com.apple.security.cs.allow-unsigned-executable-memory` **only if**
needed (pure Swift usually isn't), `disable-library-validation` only if
loading extension dylibs (we don't). Default = runtime + timestamp, no
sandbox (a sandboxed AX client cannot drive other apps — sandbox is
structurally incompatible with the product).

**Current-machine reality:** 0 codesigning identities exist, so first
installs use ad-hoc: `codesign --sign -`. Consequence (§2.1): every
rebuild → new CDHash → re-grant Accessibility (and Screen Recording).
Document this in the README install section with the exact Settings
pane; provide a `coreuse check_permissions` diagnostic tool so the agent
can detect "grant lost after rebuild" programmatically instead of
failing mysteriously mid-task.

### 12.4 Notarization (when Developer ID available)

```sh
ditto -c -k --keepParent ~/.local/bin/coreuse coreuse.zip   # or .app/.dmg
xcrun notarytool submit coreuse.zip --apple-id … --team-id … --password … --wait
xcrun stapler staple ~/.local/bin/coreuse                    # best-effort for bare binaries
spctl -a -vv ~/.local/bin/coreuse
```

Note: `notarytool` is present (`xcrun notarytool --help` OK), `stapler`
present. Bare-binary stapling is limited (that's why munim shows
"does not seem to be an app" under `spctl` yet runs fine — Gatekeeper
app- assessment doesn't apply the same way to a user-launched CLI in
`~/.local/bin`). If clean `spctl` matters for distribution, wrap in a
`.app` or `.dmg` — local/personal installs (the munim precedent) don't
need it. Keep install scripts honest about which mode they're in.

### 12.5 Install layout

| Path | What |
|---|---|
| `~/.local/bin/coreuse` | signed universal binary (MCP entrypoint) |
| `~/.config/coreuse/deny.txt` | optional deny-list overrides (absent = defaults) |
| `~/.local/share/coreuse/audit.jsonl` | audit log (0600) |
| `~/Library/Logs/coreuse/` | optional stderr mirror if host redirects |

MCP host config: `{"command":"/Users/<user>/.local/bin/coreuse","args":[]}`.
No daemon, no launchd job in v1 (stdio server lives with its client).

Env knobs (all optional): `COREUSE_AX_TIMEOUT` (default 2.0s),
`COREUSE_MAX_ELEMENTS` (2000), `COREUSE_LOG_LEVEL` (info|debug),
`COREUSE_ALLOW_CLIPBOARD` — **not implemented in v1**, listed here only
so the name is reserved and not squatted by a future insecure default.

## 13. v1 tool spec (summary)

Exact schemas live in `Tools.swift` `inputSchema`s; contracts:

| Tool | Inputs (key) | Returns |
|---|---|---|
| `check_permissions` | — | `{accessibility:bool, screen_recording:bool, fix_urls}` |
| `list_apps` | `{include_background?}` | `{apps:[AppInfo]}` |
| `activate_app` | `{bundle_id?\|pid?\|name?, wait_ms?, launch_if_missing?}` | `{pid, bundle_id, is_active}` |
| `get_app_state` | `{pid?\|bundle_id?, max_elements?, prune_layout?}` | snapshot §6.2 (flat elements, windows) |
| `click` | `{element_id?\|match?\|x,y, pid?, button?, confirm?}` | `{via:"ax-press"\|"ax-menu"\|"events", frame?}` |
| `set_value` | `{element_id\|match, value, submit?, confirm?}` | `{via:"ax"\|"focused-type", new_value_len}` |
| `type` | `{text, element_id?\|match?, pid?, submit?}` | `{chars, via}` |
| `press_key` | `{key, pid?, confirm?}` | `{key, vk}` |
| `screenshot` | `{pid?\|window_id?\|display?, max_dimension?, rect?}` | image block + `{pixel_w,h, point_w,h, scale}` |
| `run_steps` | `{steps:[{tool,arguments}], stop_on_error?, session_id?}` | `{results:[…], snapshot_id?}` |

All tools accept optional `session_id` (§9.1) and `confirm` where §10.3
applies. Naming note for the parent synthesizer: the brief calls the
text tool `type`; the incumbent server uses `type_text`-style names.
Either is fine — pick one and keep `tools/list` descriptions explicit
("type — enter literal text; press_key — single keys/chords") so agents
don't confuse them. (If both names are registered as aliases, every
host shows duplicate tools; don't.)

## 14. Risks & open questions for synthesis

1. **TCC identity churn on ad-hoc builds** (0 Developer IDs on this Mac)
   — biggest day-1 friction; mitigated by `check_permissions` + docs,
   solved properly only with Developer ID signing. Parent/other agents:
   confirm whether a Developer ID is available to the project owner.
2. **Sparse AX in Electron/Chromium** (Chrome, T3 Code itself): web
   content appears as one `AXWebArea` with inconsistent children;
   `get_app_state` budgets and `match` hints must degrade gracefully,
   and coordinate/element-region screenshots become the fallback read
   path. Expect per-app variance; QA matrix should include Safari
   (rich AX), Terminal (verified rich), Chrome (sparse), Finder.
3. **macOS 26 SDK churn:** host SDK 27.2 deprecates fast
   (`CGWindowListCreateImage` gone, `SCScreenshotManager` gained
   `captureScreenshot` in 26). Pinning to the 14.0 API subset (§8) is
   the hedge; re-verify headers on each Xcode bump.
4. **`CGEventPostToPid` coverage:** works for keyboard/mouse to most
   apps but some targets (secure-entry terminals, remote-desktop
   clients, locked screens) ignore synthetic events; AX paths (§7) are
   the reliable route — CGEvent is fallback, and `type` into a
   background app remains best-effort even after auto-activate.
5. **Swift 6 concurrency vs C AX APIs:** `AXUIElementRef` is not
   `Sendable`; plan for `@preconcurrency` confinement wrappers (§4)
   rather than scattering `nonisolated(unsafe)`.
6. **Screen Recording first-run UX:** grant + possible relaunch
   requirement varies by macOS version; keep `screenshot` optional-path
   so AX-only tasks never block on it.
