# munim-computer-use — reverse-engineering report (Agent A)

For: `coreuse` implementation synthesis. Date: 2026-12-09 (this Mac, darwin arm64).
Method: Code Mode `search({namespace:"munim-computer-use"})` enumeration (41 tools,
full descriptions + TypeScript signatures preserved verbatim in
[munim-tools.json](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/coreuse-research/munim/munim-tools.json)),
plus non-destructive binary inspection (`file`, `ls -l`, `codesign -dvv`, `otool -L`,
`strings`, `nm`). No desktop/browser tools were invoked live; no clipboard was read;
no secrets touched. Claims below are tagged **[doc]** (tool description/signature),
**[bin]** (strings/symbols/linked frameworks), or **[inf]** (inference).

---

## 1. Binary & registration facts

| Fact | Evidence |
|---|---|
| Path `~/.local/bin/munim-computer-use`, 2,926,800 bytes, `rwxr-xr-x srihari:staff`, mtime 2026-12-07 18:42 | `ls -l`/`stat` **[bin]** |
| Mach-O universal (x86_64 + arm64), 2.8 MB | `file` **[bin]** |
| Code-signed: Developer ID Application: Sheehan Munim (6T5J6U2UVT), hardened runtime v14.0, timestamp 2026-12-05 | `codesign -dvv` **[bin]**; "Apple-notarized" per `~/.config/opencode/AGENTS.md` **[doc]** |
| Version 0.17.0 | `AGENTS.md` only — binary has **no working `--version`** (see §9) **[doc]** |
| Swift program, module `munim_computer_use`, with `runJSONRPCLoop` (stdio MCP) and `installExitCleanupSignals` | `nm` symbols **[bin]** |
| Registered in `~/.config/opencode/opencode.json:98-104` as bare `command: ["/Users/srihari/.local/bin/munim-computer-use"]`, no args/env/profile | read of config **[doc]** |
| Permissions granted (per AGENTS.md): Accessibility + Screen Recording on the binary; the launching app may also need them | AGENTS.md **[doc]** |

Linked frameworks that matter (`otool -L`, both archs) **[bin]**: Foundation, AppKit,
ApplicationServices, Carbon, CoreGraphics, CoreMedia, ImageIO, QuartzCore,
**ScreenCaptureKit, VideoToolbox, Vision**, plus Swift runtime libs. Private framework
used at runtime (dlopen-style, not in `otool -L`): **SkyLight**
(`/System/Library/PrivateFrameworks/SkyLight.framework/.../SkyLight`) — see §5.

---

## 2. Tool catalog (41 total: 20 native desktop + 21 `browser_*`)

All tools return `Promise<unknown>`; in practice a text result (some with an image).
"Returns" below is the documented text content; exact payload schemas were **not**
captured by live calls **[inf from doc]**.

### 2.1 Native desktop tools (20) — no `session_id` on any of these **[doc]**

Shared params on most action tools **[doc]**:
`return_state?: boolean` — after acting, wait ≤2 s for the app to react and append a
fresh `get_app_state` of the last-read app (new ids replace all earlier ids);
`state_query?: string` — with `return_state`, only list elements whose
role/label/value contains the text (same semantics as `get_app_state.query`).

Targeting convention **[doc]**: pass `element_id` **xor** `x`+`y` (screen points),
never both. Element-id is preferred; coordinates come from screenshot/zoom pixels
mapped via the capture's stated origin + pixels-per-point.

| Tool | Purpose | Key params (req `!`, opt `?`) | Returns **[doc]** |
|---|---|---|---|
| `list_apps` | List running apps: bundle id, pid, window count, frontmost. First call to learn exact `app` values; disambiguates multi-instance apps by pid + main-window title | — | text list; prefer instance with windows **[doc]** |
| `get_app_state` | Read app's AX tree as indented outline; interactive elements get `[e12]` ids. Dialog/sheet/popover scopes to its controls; offscreen rows skipped unless asked; OCR fallback elements when AX exposes little | `app!` (name/bundle/pid/`"frontmost"`), `window?` (0-based idx or `"agent"`), `query?`, `max_elements?` (default 800; with query = max matches), `max_depth?` (default 18), `ocr?` `"auto"\|"always"\|"never"` (default auto), `offscreen?` (default false) | outline text; read-only, no focus change **[doc]** |
| `launch_app` | Start not-yet-running installed app by system-listed name (unique prefix ok, e.g. `"calc"`) or bundle id; waits for first window. Already-running → no-op, returns pid. macOS: opens **without** bringing to front | `app!`, `wait_seconds?` 0–30 (default 10; 0 = fire-and-return) | app name + pid **[doc]** |
| `activate_app` | Bring app windows to front + keyboard focus. Rarely needed — element actions/type/press work in background. Side effect: user's window loses focus | `app!` | confirmation text **[doc]** |
| `list_displays` | List displays: index, resolution, position (for `screenshot(display:N)` + coordinate maths) | — | text list **[doc]** |
| `click` | Click element (AX press action preferred, works offscreen/scrolled-out) or point. Position-clicks are hit-test-verified + scrolled into view; covered target ⇒ fail, nothing pressed. Checkbox/radio reports new state; unchanged toggle = error. `click_count` 1/2. Agent pointer overlay moves; user's pointer never moves (macOS) | `element_id?` xor `x?`+`y?`, `click_count?`, + shared | result text; `via cursor` note only on Win/Linux **[doc]** |
| `right_click` | Secondary click to open context menu; follow with `get_app_state`, then `click` a menu item | `element_id?` xor `x?`+`y?`, + shared | result text **[doc]** |
| `hover` | Move agent pointer over element/point to reveal hover menus/tooltips/drag handles; nothing pressed | `element_id?` xor `x?`+`y?`, + shared | result text **[doc]** |
| `drag` | Press-move-release. Each end independently element-id or coordinates. macOS: must stay inside one app window; never moves user's pointer **[doc]** | `from_element_id?`/`from_x?`+`from_y?`, `to_element_id?`/`to_x?`+`to_y?`, + shared | result text **[doc]** |
| `scroll` | Scroll lines over element (nearest scrollable ancestor) or last-inspected app (macOS background) / under pointer (Win/Linux). Only scrolls, never clicks | `direction?` up/down/left/right (default down), `amount?` 1–100 (default 5), `element_id?`, `x?`/`y?` (remote-control only, else ignored), + shared | result text **[doc]** |
| `type_text` | Type literal text char-by-char as keystrokes into focused field (optionally focus `element_id` first). Inserts at caret, does **not** clear. Does not take user's keyboard on macOS/Windows. **Password fields refused by default** (see §7) | `text!`, `element_id?`, + shared | result text **[doc]** |
| `press_key` | One named key ± modifiers, to the working app (last clicked/focused). Keys: single char (resolved via current keyboard layout) or named: return, tab, escape, space, delete, backspace, forwarddelete, up/down/left/right, home, end, pageup, pagedown, insert, f1–f20, punctuation names (minus, equal, leftbracket, …, grave), numpad0–9, numpadadd/subtract/multiply/divide/decimal/enter. Never for agent Chrome tabs | `key!`, `modifiers?` Array<string> ∈ cmd/shift/alt/ctrl/fn, + shared | result text **[doc]** |
| `set_value` | Replace field's entire contents via AX in one step, no keystrokes. Preferred for long values/pre-filled fields; if field rejects it, result says so → fall back to click+`type_text`. Previous value discarded | `element_id!`, `value!`, + shared | result text **[doc]** |
| `select_text` | Select char range in a text element via AX (for copy/partial replace). Selection only, text unmodified | `element_id!`, `start?` (default 0), `length?` (default to end), + shared | result text **[doc]** |
| `screenshot` | Capture app's largest window or whole display. Result text states screen origin + pixels-per-point for pixel→point mapping. Read-only, window not raised/focused. For Chrome agent tabs use `browser_screenshot` instead | `app?` xor `display?` (also accepts `"frontmost"` as app), `format?` png (default)/jpeg, `quality?` 1–100 (default 55, jpeg only), `max_width?` (default 1400) | image + mapping text **[doc]** |
| `zoom` | Full-res capture of a screen region to read small text. Two corners in screen (click) coordinates; result explains pixel→screen mapping | `x0! y0! x1! y1!`, `max_width?` (default 1400) | image + mapping text **[doc]** |
| `clipboard_read` | Read plain-text clipboard (e.g. after `press_key cmd+c`). Images/files → "no text". Warned: may hold private data | `max_chars?` (default 20000, max 200000; truncation note with full length) | clipboard text **[doc]** |
| `clipboard_write` | Replace clipboard with plain text (for paste via `press_key cmd+v` where `set_value` rejected / `type_text` slow). Does not paste. **Overwrites user's clipboard, not restored** — must tell user | `text!` | chars written + warning **[doc][bin]** |
| `wait` | Pause for UI to catch up; sends no input. Follow with `get_app_state`/`screenshot` | `seconds?` (default 1, max 30) | confirmation **[doc]** |
| `run_steps` | Sequential batch ≤20 steps, stop-at-first-failure, each step = `{tool, args?}` executed exactly like a direct call (same policy/id/password checks). **Cannot nest `run_steps`.** Result lists every step outcome; failure thereafter not run | `steps!` Array<{`tool!`: string, `args?`: object}>, `return_state?`, `state_query?` | per-step outcomes **[doc]** |

> `run_steps` doc contradiction to resolve in coreuse **[doc]**: prose says
> "Put `return_state` on `run_steps`, not on a step"; its own param JSDoc says
> "Pass `return_state` to the last step". The prose also says ids "stay valid until a
> step reads the app again" — i.e. a step that re-reads invalidates prior ids.

### 2.2 Browser tools (21) — all take `session_id` + usually `tab_id`

Shared params on browser **action** tools **[doc]**:
`session_id?: string` (1–128 chars; §4) · `return_state?: boolean` (append fresh
`browser_snapshot` + readiness after acting; snapshot indices replace earlier ones) ·
`wait_for_selector?: string` (CSS selector, visible element in page/iframes/open
shadow roots; **requires `return_state` on actions**) ·
`wait_timeout_ms?: number` (default 8000, max 10000, 0 = check once; timeout reports
how many frames couldn't be searched, preserves action success, and never by itself
means failure — re-snapshot, don't blindly repeat).
Addressing: `index` (from latest `browser_snapshot`, may name frame elements, pressed
at their page position) xor `x`+`y` (CSS pixels). Covered element ⇒ fail naming what
is in front, nothing pressed **[doc]**.

| Tool | Purpose | Key params | Returns **[doc]** |
|---|---|---|---|
| `browser_open_tab` | Open URL in new **background** tab in agent's labelled tab group in user's signed-in Chrome | `url?` (default `about:blank`), `session_id?` | `tab_id` **[doc]** |
| `browser_list_tabs` | List agent-group tabs (+ active mark); `all=true` → every tab incl. user's. Also lists agent tabs closed in last hour, who/why | `all?` (default false), `session_id?` | tab list with `tab_id`s **[doc]** |
| `browser_use_tab` | Adopt user's already-open tab (signed-in/mid-flow). Not moved into group, not activated, not reloaded. Never closed by cleanup. Ask user first if they're actively in it. Can re-take a tab held under same `session_id` by an earlier (crashed) server process | `tab_id!`, `session_id?` | confirmation **[doc]** |
| `browser_release_tab` | Hand tab back to user: adopted → restored as-is; agent-opened → leaves group, stays open as user's tab, immune to cleanup | `tab_id!`, `session_id?` | confirmation **[doc]** |
| `browser_close_tab` | Close one agent tab (unsaved state lost); adopted tab is released instead | `tab_id?` xor `index?` (1-based; fallback mode only), `session_id?` | confirmation **[doc]** |
| `browser_close_all_tabs` | Close all agent-opened tabs (incl. click-opened popups), remove tab group. Auto-run by MCP process at session end — release first anything user should keep | `session_id?` | confirmation **[doc]** |
| `browser_select_tab` | Make an agent tab the visible one. Rarely needed (everything else works in bg). `bring_to_front=true` raises Chrome window over user's work — last resort, never just to look (use screenshot). User's own tabs never selected | `tab_id?` xor `index?`, `bring_to_front?` (default false), `session_id?` | confirmation incl. "not brought to front" **[doc]** |
| `browser_navigate` | Point a tab at a new absolute URL; unsaved state lost; indices reset → re-snapshot after | `tab_id!`, `url!`, + shared | result (+ snapshot if `return_state`) **[doc]** |
| `browser_snapshot` | List interactive elements (links/buttons/inputs/tabs/checkboxes/rows…) with indices for click/fill/etc., + title/URL. Inputs show type (`input[password]`), editable→`[editable]`, toggles show `(checked)`/`(unchecked, disabled)`. Frame controls listed after page's, frame-marked, indices fully usable. Auto-scopes to topmost visible dialog (`dialog:` line). Paginated; **indices global across pages of unchanged UI** | `tab_id!`, `offset?` (default 0), `limit?` 1–250 (default 250), `wait_for_selector?`, `wait_timeout_ms?` — note: **no `return_state` here** | indexed list + scope/total/truncation **[doc]** |
| `browser_click` | Click index or CSS point in bg tab with trusted mouse input; scrolls into view; covered ⇒ fail naming cover. Checkbox/radio/switch reports new state. Click-opened tabs (target=_blank/popup) join agent tabs | `tab_id!`, `index?` xor `x?`+`y?`, + shared | result (+state) **[doc]** |
| `browser_hover` | Rest pointer on element/point (trusted mouse move, nothing pressed) to open menus/tooltips | `tab_id!`, `index?` xor `x?`+`y?`, + shared | result (+state) **[doc]** |
| `browser_type` | Type at caret into **focused** field (click first); does not clear. Trusted input events | `tab_id!`, `text!`, + shared | result (+state) **[doc]** |
| `browser_fill` | Replace whole field value: focus by index, select-all, enter via Chrome text input (trusted events). input/textarea/contenteditable, incl. shadow roots; wrapper-with-one-field index works; `""` clears. Reply verifies exact value (or what page imposed; not for passwords) | `tab_id!`, `index!`, `text!`, + shared | verified-value text **[doc]** |
| `browser_press_key` | Key in bg tab only (never reaches Chrome UI shortcuts). Enter/Tab/Escape/Backspace/Delete/Arrows/Home/End/PageUp/PageDown/Space/F1–F12/single char; combo `'cmd+a'` also accepted. Editing shortcuts cmd≡ctrl everywhere. Replies with focus + selection count. Tab fails rather than leave focus put; Backspace verifies change | `tab_id!`, `key!` (1–40 chars), `modifiers?` ≤4 ∈ cmd/ctrl/alt/shift, + shared | focus/selection report **[doc]** |
| `browser_select_option` | Choose native `<select>` option by value-or-label (exact, else case-insensitive whole-label; multi-select takes exact set). Fires real input/change. Missing/disabled ⇒ nothing chosen, options listed. Custom dropdowns: click+click instead | `tab_id!`, `index!`, `values!` 1–100, + shared | result (+state) **[doc]** |
| `browser_upload_file` | Attach files to `input[file]` (or its label's index) as if picked; no picker, no mouse/keyboard; page gets change event (may auto-upload immediately → check page state before re-attaching). Never click a file input to open picker (undrivable) | `tab_id!`, `index!`, `paths!` 1–50 absolute regular files on Chrome's machine, + shared | files page received **[doc]** |
| `browser_read` | Page text in reading order: `#` headings, paragraphs, lists, tables, incl. offscreen; frames appended under `[frame "name"]`. Chunked read | `tab_id!`, `max_chars?` (20000 default, 200000 max), `offset?`, `query?` (case-insensitive lines + neighbours + heading), `include_links?` (≤150) | text chunk + continuation note **[doc]** |
| `browser_screenshot` | Image of the tab as Chrome renders it alone (frames/canvas/video incl.), **without selecting tab, raising window, or capturing the screen** | `tab_id!`, `format?` png/jpeg, `quality?` 1–100 (55), `max_width?` (1400) | image + CSS-size/coordinate mapping text **[doc]** |
| `browser_page_errors` | JS exceptions + console errors (since load, Chrome-retained, latest 50) and failed requests since attach (network errors, HTTP ≥400), oldest first, with ages. URLs stripped of query/fragment/credentials; headers/cookies/bodies never read. Watch-start time stated; pre-attach marked "earlier". Read-only, no reload | `tab_id!`, `session_id?` | error list **[doc]** |
| `browser_handle_dialog` | Answer JS dialog (alert/confirm/prompt/leave-page). While open, page paused: snapshot shows type/message/`dialog_id` instead of page; other commands on tab refuse. Wrong/stale `dialog_id` ⇒ refused. Dialogs predating attach can't be answered (user does). Confirm can be destructive — read message, ask user first | `tab_id!`, `action!` accept/dismiss, `prompt_text?` (accept+prompt only), `dialog_id?`, `session_id?` | confirmation **[doc]** |
| `browser_request_credentials` | User enters secrets in a Chrome window naming the real origin; values go straight into page inputs, **never returned to agent**. Alternative: host-app secret file per field (`value_file`, all-or-none, only inside host-allowed dirs — `COMPUTER_USE_SECRET_FILE_DIRS` **[bin]**). Waits ≤ `timeout_seconds`; self-closes if user types in page instead/page moves — don't re-ask same fields. Agent then clicks sign-in itself | `tab_id!`, `fields!` 1–6 × {`index!`, `kind?` username/email/password/code/text (inferred if omitted), `value_file?`}, `reason?`, `timeout_seconds?` (180 default, 600 max), `session_id?` | *"filled/cancelled/timed-out" only — never values* **[doc]** |

Full per-param JSDoc (defaults/bounds) is in munim-tools.json `signature` fields.

---

## 3. Interaction model — coreuse must replicate this shape

**Loop: discover → snapshot → act by id → re-snapshot.** **[doc]**

1. `list_apps` → exact `app` string (prefer window-owning instance; pid breaks ties).
2. `get_app_state(app, query?)` → AX outline with ephemeral `[eXX]` ids. Cheaper and
   exact vs screenshot; use screenshot only for canvas/custom drawing or verification.
3. Act by `eXX` (preferred) — actions re-validate the id before firing (below).
4. Re-snapshot after any UI change, or pass `return_state=true` to get the fresh
   outline (≤2 s settle wait) appended in the same call; `state_query` filters it.

**Element ids are per-snapshot and ephemeral** **[doc]**: "ids are per-snapshot…
Each id is rechecked before an action: one whose element is gone or has changed
fails instead of acting on something else." Binary corroboration **[bin]**:
`Registry` (id→element store), `Fingerprint` struct + equality (role/label/value/
geometry fingerprint compared at action time), `resolveTargetPid`, `WindowLook`.
Any re-read **`return_state` refresh replaces every earlier id** — old ids must be
treated as dead even if numbers recur. Browser indices mirror this contract:
snapshot again after UI changes; unchanged UI keeps global indices across
pagination; navigation resets them **[doc]**.

**Click pipeline** **[doc][bin]**: if element has an AX press action → `AXPress`
(no coordinates needed, works scrolled-out). Else: compute point
(`verifiedClickPoint`, `visibleCenter`, `viewportRect`, `isInWebContent`,
`describeHit`), hit-test with the app's own test, scroll-to-visible if needed,
refuse if something else is on top. Toggles read back (`toggleValue`,
`checkedToggle … before`) and an unchanged toggle is an **error**, not silent success.
For position-only clicks (web content, no press action) and drags, events are posted
to the target pid in the background (see §5) — macOS user pointer never moves;
agent's own pointer **overlay** moves to the target (companion app, §5).

**Text entry, three routes** **[doc][bin]**: `set_value` (AX `AXValue` set,
`insertTextWithoutFocus`/AXInsert) → `type_text` (synthesized keystrokes,
`synthesizeTypedText` + `currentLayoutKeyMap`/`resolveKey` for layout-correct
codes, `withKeyboardFocus(pid,window,keys)` when focus is required) →
`press_key` for named keys/shortcuts. Password/secure fields refused in
`type_text`/`set_value` paths (`refuseSecureFieldInput`) unless
`COMPUTER_USE_ALLOW_SECURE_FIELD_INPUT=1` **[bin]** — see §7.

**AX tree shaping** **[doc][bin]** (`OutlineWalk`, `AXEventMonitor`): interactive
elements only in outline; rows of long lists and scrolled-out content skipped
(`offscreen=true` overrides; prefer scroll/query — output can balloon); a blocking
dialog/sheet/popover scopes the outline to its controls; attributes read include
`AXRole/AXChildren/AXParent/AXDescription/AXEnabled/AXFocused/AXPosition/AXSize/
AXValue/AXSelectedTextRange/…` and actions via `axActions`; notifications observed
(`AXObserver`: `AXFocusedUIElementChanged`, `AXValueChanged`, `AXCreated/Destroyed`,
`AXMenuOpened/Closed`, `AXLayoutChanged`, …) presumably to invalidate/refresh
snapshots **[inf]**. When an app exposes no labelled controls, Vision OCR text is
listed with clickable ids (`ocr:"auto"` default) — OCR ids accept
click/hover/right_click/drag but **not** set_value/select_text **[doc]**.

**Browser snapshot model** **[doc]**: extension enumerates interactive controls
(not a DOM dump) with stable-per-unchanged-UI integer indices, frame annotation,
dialog scoping, and pagination (`offset`/`limit`, scope/total/truncation reported).
`browser_read` is the text path; snapshot is the action path.

## 4. `session_id` isolation (browser-only) **[doc][bin]**

- Param on every `browser_*` tool: optional string, 1–128 chars, non-blank
  (exact validation error string in binary: `"error: session_id must be a
  nonblank string of at most 128 characters"` **[bin]**).
- Semantics: "Stable task or thread ID. Pass the same value on every browser call
  for this task. Different IDs isolate tabs and cleanup **within one MCP
  process**. Omit for the default process session." **[doc]**
- **Serialisation**: calls sharing a `session_id` run in order in the extension and
  queue behind each other; parallel work needs distinct ids (timeout hint text
  **[bin]**). Cleanup is per-session: `browser_close_all_tabs` closes only that
  session's tabs/group.
- **Crash/restart recovery**: a tab adopted under a `session_id` can be re-taken by
  a later server process with the same id ("also takes back a tab still held under
  the same session_id by an earlier MCP server process") **[doc][bin]** —
  `BrowserBridge` ownership tracking (`ownedSince`, `hostHistory`, `ownerDetail`,
  `connectionGeneration`) **[bin]**.
- **Asymmetry to note for coreuse**: desktop tools have *no* session concept —
  element registry, "last-read app" (for `return_state`/`press_key`/`scroll`
  targeting), and last-focused app are **per-MCP-process** implicit state **[doc]**.
  Two concurrent MCP processes against the same apps share nothing and can
  invalidate each other's assumptions only via the apps themselves.

## 5. macOS APIs implied (evidence-graded)

| Capability | API / mechanism | Evidence |
|---|---|---|
| AX tree read, press, set value, select text, scroll-to-visible | `AXUIElement` (`AXValue`, `AXPress`, `AXChildren`, `AXFocusedUIElement`, `AXSelectedTextRange`, `AXScrollToVisible`, `AXIncrementor`…), `AXObserver` notifications, `_AXUIElementGetWindow` (private-ish HIServices helper to map element→window) | strings + `nm` (`axString/axBool/axChildren/axActions/axPoint/axElement`, `AXEventMonitor`) **[bin]**; roles/actions enumerated in strings **[bin]** |
| App enumeration/launch/focus | `NSRunningApplication`, `NSWorkspace` (with `Process` launch fallback; timeouts instrumented), pid-based window targets (`WindowTarget`, `makeWindowTarget(pid,window)`, `windowTarget(for:)`, `windowTarget(under:point)`) | `nm` **[bin]**; `launch_app`/`list_apps` docs **[doc]** |
| **Background mouse/keyboard posting without focus theft or pointer theft** | **SkyLight private framework**: `SLPSPostEventRecordTo`, `SLEventPostToPid`, `_SLPSGetFrontProcess`, plus `CGEvent` + `CGEventSetWindowLocation` (event record retargeted to the pid's window). Internal names: `SkyLight.postToPid/postEventRecord/getFrontProcess/getProcessForPID`, `postClick(at:clickCount:pid:)`, `backgroundDrag(from:to:)`, `RemoteControl.typeText/pressKey` delivery closures | strings + `nm` **[bin]** — this is the load-bearing trick: events delivered to a background pid's window; user's pointer/keyboard untouched on macOS **[doc]** |
| Key synthesis | `CGEvent` keyboard events w/ layout-resolved keycodes (`currentLayoutKeyMap`, `parseKeyName`, `resolveKey`); `withKeyboardFocus` temp-focus wrapper; `insertTextWithoutFocus` (AX-insert for fields that refuse keystrokes) | `nm` **[bin]** |
| Screenshots (window/display/region) | **ScreenCaptureKit**: `SCShareableContent` (`getShareableContentExcludingDesktopWindows:onScreenWindowsOnly:`), `SCStream`/`SCStreamOutput`/`SCStreamDelegate`, `SCDisplay`; `DisplayCache` (sharp: `backingScale(for SCDisplay)`, `captureMappingText` = origin+scale reporting). **Fallback to `/usr/sbin/screencapture`** on SCK timeout/no-image, with logged warning; encode via ImageIO to PNG/JPEG; `captureWindowImage(windowID:)` CGWindow path also present | `nm` + strings **[bin]**; `"screencapture fallback failed too"` error **[bin]** |
| OCR fallback | **Vision**: `VNRecognizeTextRequest` (`ScreenText.recognize(CGImage,in:rect,timeout:)`) over captured window image; results become pseudo-elements with ids | `nm` + strings **[bin]**; requires Screen Recording **[doc]** |
| Clipboard | `NSPasteboard` plain text **[inf]** — strings show `clipboard_read/write` texts, truncation/empty handling; framework not directly named in strings | **[inf]** |
| Agent cursor overlay | Companion app **`MunimAgentCursor.app`** materialised at runtime (`com.munimtech.computer-use.agent-cursor`), `OverlayController`/`AgentCursor`/`CursorOverlay`, Unix-socket control (`cursor-overlay --socket <path>`, `COMPUTER_USE_BRIDGE_SOCKET` family), launched via `NSWorkspace` w/ `Process` fallback. Shows agent pointer without moving user's **[bin]** |
| User-key holding | `UserKeyHold` class + `MUNIM_COMPUTER_USE_HOLD_USER_KEYS` env — presumably masks/holds user keystrokes during sensitive delivery windows **[inf]** | `nm`/strings **[bin]** |
| Chrome bridge transport | **Native Messaging** host `com.munimtech.computer_use.desktop` (manifest dir `NativeMessagingHosts`), length-prefixed JSON ("native messaging payload exceeds…", "got no reply from Chrome's extension within…"), plus a local **RPC socket bridge** (`BrowserBridge.startRpcListener/startRpcClient`, `callViaRpc`, `performDirectCall`, `rpcPending`, peer client ids) so multiple MCP processes can share/own one extension connection | strings + `nm` **[bin]** |
| Carbon | Linked (`Carbon.framework`) but no examined symbol/string proves a use-case (legacy hotkey/event APIs?) | `otool -L` only — **unverified purpose** **[bin]** |

Extension-side input mechanism (CDP `Input.*` vs extension-injected trusted events)
is **not named in binary strings**; descriptions consistently say "real (trusted)
mouse input"/"Chrome's own text input"/"trusted input events" in background tabs
**[doc]**, which in practice means the extension drives Chrome's input pipeline
rather than `DOM`/JS `.click()`/`.value=` **[inf — mechanism unverified]**.

## 6. Browser background-tab behaviour **[doc]**

- **Agent tab group**: `browser_open_tab` creates tabs in a labelled group in the
  user's signed-in Chrome, **in the background** — user keeps their own tab.
  Popup/`target=_blank` tabs opened by agent clicks join the group.
- **Everything works backgrounded**: snapshot/read/screenshot/click/hover/type/
  fill/press_key/select_option/upload_file — tab not selected, window not raised,
  screen not captured (screenshot is per-tab render). Frame content (iframes,
  shadow roots) fully addressable by index.
- **Never desktop-key/pointer tools on agent tabs**: `type_text`/`press_key`/
  `click` go to the frontmost Chrome window = possibly the user's. Explicit,
  repeated warning in every relevant description **[doc]**.
- **Adoption** (`browser_use_tab`): user's tab stays in user's window/group,
  untouched (no move/activate/reload); agent drives it in place; cleanup releases
  rather than closes. Requires extension connection (desktop AX fallback:
  `get_app_state` on Chrome window + `click`) **[doc][bin]**.
- **Lifecycle hygiene**: server exit auto-closes agent tabs + group
  (`installExitCleanupSignals` **[bin]**); `browser_close_all_tabs` at task end;
  `browser_release_tab` before exit for anything user keeps; `browser_list_tabs`
  audits tabs closed in the last hour (who/why) **[doc]**.
- **Fallback mode (extension absent/older)**: limited — `index`-based close/select
  (1-based position), no `tab_id`; older extension ⇒ `wait_for_selector`, snapshot
  `offset`/`limit` silently ignored (note in result, reload at
  `chrome://extensions`) **[doc][bin]**. Isolated sessions and site-rule policy
  **require** the extension (hard errors) **[bin]**.
- **Dialogs**: JS dialog pauses page; snapshot surfaces it (`dialog_id` like `d3`);
  all other commands on that tab refuse until answered; stale-id answers refused.

## 7. Safety / policy rules inferred

Two independent layers: a **user policy file** and **hard-coded refusals**.

**User Computer Use policy** (`PolicyStore`, `PolicyRule` enum **[bin]**):
- Per-app rules checked before read/control: `checkApp(name:id:)`, `checkApp(_:)`;
  cached by path + mtime stamp (`cachedPath/cachedStamp/cached`, NSLock) so edits
  hot-reload **[bin]**.
- Rule values include at least background-allow vs `foreground` (foreground is a
  *stronger* requirement than allow — strings: user's policy "keeps the agent in
  the background (`"foreground"` is not `"allow"`)") **[bin]**. Actions needing a
  front window trigger `foregroundRequired` → interactive **confirm dialog**
  (`PolicyStore.confirm(title:detail:)` with an `NSTimer` timeout **[bin]**):
  *"Your Computer Use policy asks before the agent reads or controls this app.
  Allowing it lasts until this agent session ends."* **[bin]**
- Denied apps hard-fail: *"…is blocked by the user's Computer Use policy…"* **[bin]**.
- Browser **site rules** enforced extension-side; if policy file has site rules but
  extension is disconnected → error (cannot enforce) **[bin]**. `DaemonState.allowed
  (app,context)` gates which running apps count as browsers (`isBrowser`,
  browser bundle-id/display-name sets) **[bin]**.
- ⚠ Policy file **path and format were not found** in strings dump
  (`"the Computer Use policy file "` prefix exists but continuation not captured);
  `PolicyRule` raw values not extracted. Coreuse must decide its own format —
  recommend JSON: `{apps:{<bundleOrName>:"allow"|"ask"|"block"|"foreground"},
  sites:{<originPattern>:same}}`. **[unverified]**

**Hard-coded refusals / protections** **[doc][bin]**:
- **Secure fields**: `type_text` into password fields refused by default;
  override `COMPUTER_USE_ALLOW_SECURE_FIELD_INPUT=1` (for throwaway credentials
  only). String: *"(COMPUTER_USE_ALLOW_SECURE_FIELD_INPUT=1 lets the agent type
  throwaway credentials.)"* focused-field note `refuseSecureFieldInput` **[bin]**.
  `browser_fill` reports value-verification "not for password fields" **[doc]**.
- **Credentials never transit the agent**: `browser_request_credentials` (Chrome
  origin-naming prompt, or host secret-file delivery restricted to
  `COMPUTER_USE_SECRET_FILE_DIRS`) **[doc][bin]**.
- **Stale-target refusal**: rearranged/gone `eXX` fails vs acting on wrong element;
  covered-target refusal naming the covering element (browser: `browser_click`
  same) **[doc]**.
- **Background-first**: no `activate_app`/tab-select unless asked; macOS pointer
  never moves; agent overlay shows intent instead. `refuseGlobalInput` symbol
  suggests explicit refusal of truly global key/mouse injection (e.g. scroll
  `x/y` "remote control only") **[bin][inf]**.
- **Clipboard**: read is opt-in per task (warns private data may be exposed);
  write destroys previous user clipboard (no restore) and requires telling user **[doc]**.
- **No irreversibility guard beyond policy**: clicks can submit/delete; dialogs
  (`browser_handle_dialog` accept) can destroy — docs push "snapshot/read first,
  ask user before confirming irreversible" **[doc]**. `run_steps` inherits all
  checks identically **[doc]** — policy is a gate, not a sandbox **[inf]**.

## 8. Failure modes (for coreuse error taxonomy)

| # | Failure | Surface text / behaviour | Seen in |
|---|---|---|---|
| 1 | Stale/gone/changed element id | action fails, nothing pressed; re-snapshot | docs "rechecked… fails" **[doc]**; `Fingerprint` **[bin]** |
| 2 | Target covered by banner/dialog/other control | fail naming what is in front; browser: same via snapshot index | `describeHit`, `browser_click` **[doc][bin]** |
| 3 | Toggle didn't change | reported as **error** (checkbox/radio unchanged) | `click` **[doc]** |
| 4 | Password/secure field | `type_text` refused; field focused-in-air "left where it is" note | strings **[bin]** |
| 5 | Policy ask/block/foreground | confirm prompt (session-scoped allow) or hard block; extension needed for site rules | `PolicyStore` **[bin]** |
| 6 | Extension not connected / older | errors + "reload at chrome://extensions"; desktop fallback on Chrome window; `wait_for_selector/offset/limit` ignored note | strings **[bin]** |
| 7 | Native host disconnect mid-call | "may or may not have happened: check with `browser_snapshot` before repeating non-idempotent action"; same-`session_id` calls queue behind the stuck one | strings **[bin]** |
| 8 | Bridge owned by another process | takeover "within a couple of seconds", extension reconnects; `browser_list_tabs(same session)` probes liveness | strings **[bin]** |
| 9 | ScreenCaptureKit hang/no image | timeout → `screencapture` fallback → encode-fail/crash messages; test hook `MUNIM_COMPUTER_USE_TEST_SCK_HANG` | strings **[bin]** |
| 10 | OCR unavailable / Vision read fail | note in outline; `"Vision could not read the window: …"` | strings **[bin]** |
| 11 | Ambiguous launch | several matches listed, none guessed; running app → pid, nothing started | `launch_app` **[doc]**; `chooseInstalledApp` **[bin]** |
| 12 | Multi-instance app | listed per-instance with main-window title + pid note; pass pid | `list_apps` **[doc]** |
| 13 | SPA not ready | `return_state` without selector = short pause only, "SPA readiness is not guaranteed"; `wait_for_selector` timeout ≠ action failure | browser docs **[doc]** |
| 14 | JS dialog open | page paused; other tab commands refuse; stale `dialog_id` refused; pre-attach dialog unanswerable | `browser_handle_dialog/snapshot` **[doc]** |
| 15 | Field rejects `set_value` | result reports rejection → click + `type_text` fallback | `set_value` **[doc]** |
| 16 | Screenshot coordinate drift | result text carries origin+scale — mandatory mapping step before coordinate clicks | `screenshot/zoom/browser_screenshot` **[doc]**; `captureMappingText` **[bin]** |

Error-string style **[bin]**: results are prose with actionable `next:` hints
(retry-once, which tool to re-observe with, which env/URL to fix) — coreuse should
adopt "error + next step" as its house style rather than bare codes.

## 9. CLI surface & hidden modes

- `--help`, `--version`, `-h`, `help`, `version` (stdin `/dev/null`, 4 s timeout):
  **all exit 0 with no output** — default mode is stdio JSON-RPC; EOF ends it
  silently. There is **no verified CLI help/version surface**; version 0.17.0
  comes only from AGENTS.md **[bin, probed]**.
- Strings reveal undocumented subcommand-style modes **[bin, NOT executed]**:
  `cursor-overlay --socket <path>`, `computer-history --root <dir>` (daemon;
  `historyDir` in profile / `COMPUTER_USE_HISTORY_DIR`), `install-native-host`
  (renders `NativeMessagingHosts` manifests into Chrome/Chromium profiles;
  "no Chrome or Chromium profile found"; unknown-option errors),
  `munim-computer-use.live-capture` (`LiveCapture`), `--profile <file|JSON>`
  (`COMPUTER_USE_PROFILE`; "ignoring unknown profile key"). I deliberately did
  **not** run `install-native-host` (writes to user profile). Coreuse: reproduce
  names only if parent wants drop-in compat.
- Env vars found in strings **[bin]**: `COMPUTER_USE_ALLOW_SECURE_FIELD_INPUT`,
  `COMPUTER_USE_AGENT_CURSOR_BUNDLE_ID`, `COMPUTER_USE_AGENT_CURSOR_NAME`,
  `COMPUTER_USE_BRIDGE_SOCKET`, `COMPUTER_USE_ENV_PREFIX`, `COMPUTER_USE_HISTORY_DIR`,
  `COMPUTER_USE_PROFILE`, `COMPUTER_USE_SECRET_FILE_DIRS`, `COMPUTER_USE_SUPPORT_DIR`,
  `MUNIM_COMPUTER_USE_EXEC_COPY`, `MUNIM_COMPUTER_USE_SHARED_EXECUTABLE`,
  `MUNIM_COMPUTER_USE_HOLD_USER_KEYS`, `MUNIM_COMPUTER_USE_TEST_SCK_HANG`.
  Bundle ids: `com.munimtech.computer-use.agent-cursor` (overlay),
  `com.munimtech.computer_use.desktop` (native host) **[bin]**.

## 10. Internal architecture (symbol-derived, labelled **[inf]**)

Single Swift binary (~2.9 MB universal). `runJSONRPCLoop` = MCP stdio server;
one `toolXxx(args:[String:Any]) -> String` per tool (`toolListApps`,
`toolGetAppState`, `toolClick`, `toolTypeText`, `toolPressKey`, `toolScroll`,
`toolSetValue`, `toolActivateApp`, `toolLaunchApp`, …) **[bin]**.
Supporting types: `Registry`+`Fingerprint` (element store/revalidation),
`OutlineWalk` (AX walk → `[e12]` outline), `WindowLook`/`WindowTarget`/
`WindowParking` (which window/pid a point or element belongs to; parking =
keeping target windows positioned for background posting **[inf]**),
`SkyLight` (private-API poster), `RemoteControl` (typed-text/key delivery
closures — background-to-pid vs foreground variants), `DisplayCache`+
`CaptureShot`/`CaptureBox` (SCK capture w/ timeout + screencapture fallback),
`ScreenText` (Vision OCR), `PolicyStore`+`PolicyRule` (policy file cache +
confirm prompt), `BrowserBridge`+`BridgeLink`/`BridgeReply` (native-messaging +
RPC socket to extension, multi-process ownership), `DaemonState`
(browser-context gating), `AgentCursor`/`CursorOverlay`/`OverlayController`
(companion overlay app), `UserKeyHold`, `LaunchAnswer`, `AXEventMonitor`.
Multi-process story (`MUNIM_COMPUTER_USE_EXEC_COPY`/`SHARED_EXECUTABLE` **[bin]**)
suggests signed-copy/`exec` anti-spoofing for TCC attribution **[inf]**.

## 11. What could NOT be verified

1. **Live tool behaviour / return payloads** — catalog is from MCP `search`
   metadata + binary; no live `list_apps`/`get_app_state`/browser calls made.
   Return shapes in §2 are doc-derived sketches, not captured outputs.
2. **CLI help/version** — probed: silent rc=0 (above). Hidden modes
   (`cursor-overlay`, `computer-history`, `install-native-host`, `live-capture`)
   — strings-only; not executed (install would mutate user profile).
3. **Policy file** location/format and `PolicyRule` raw values.
4. **Chrome extension internals** — no extension code inspected; CDP-vs-other
   trusted-input mechanism unconfirmed. Native-host name + transport are bin-verified.
5. **`run_steps` `return_state` placement** — description and its own JSDoc
   contradict (§2.1 note); needs a live probe by parent if coreuse copies it.
6. **Carbon framework purpose; `WindowParking` exact semantics; `UserKeyHold`
   mechanics; clipboard API** (NSPasteboard inferred).
7. Nested-object param types in munim-tools.json are top-level only
   (`fields[]`, `steps[]` details live in the verbatim `signature` strings).

## 12. Counts

- **41 tools**: 20 desktop, 21 `browser_*`. All 41 verified present both in
  Code Mode search **and** as names/symbols inside the binary.
- Machine-readable catalog: `munim-tools.json` (41 entries: name, path,
  category, full description, top-level params with required/optional + types,
  verbatim signature).
