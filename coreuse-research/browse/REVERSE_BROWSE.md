# REVERSE_BROWSE — opencode `browse` MCP (26 tools) vs built-in `browser` (44 tools)

Teardown for the new macOS computer-use MCP server **`coreuse`** (parent synthesis input).
Catalog-only reverse engineering: no browser was launched, no tab opened, no secrets/clipboard read.

## Provenance / verification log

| Item | Evidence (this Mac, darwin arm64) |
|---|---|
| Host | macOS 26.6.2 (25G83), `uname -m` = `arm64` |
| Method | Code Mode `search()` tool-catalog enumeration only |
| Browse call | `search({namespace:'browse', limit:30, offset:0})` → `remaining:0`, 26 items |
| Browser call | `search({namespace:'browser', limit:50, offset:0})` → `remaining:0`, 44 items |
| Sanity check | `search({query:'browse'})` paginated (10/page, 97 remaining incl. unrelated `munim-computer-use`/`t3-code` tools) — namespace listings above are the exhaustive source |
| Machine-readable artifact | `browse-tools.json` (same directory): all 70 exact `path` / `description` / `signature` strings copied programmatically from `search()` output, plus parsed top-level `parameters[]`. Round-trip verified: counts 26/44/70, signature+description equality vs source asserted in the generating script |
| Not verified | Runtime behavior by invocation (would open real tabs). Claims below rest on catalog descriptions/signatures; inferred items are marked *(inferred)* |

Conventions: `*` after a param = required in the signature. Params are listed by exact name;
full types/defaults/patterns are in `browse-tools.json:layers.*.tools[].signature`.

## 1. What the two layers are

| | Layer A: `tools.browse.*` (26) | Layer B: `tools.browser.*` (44) |
|---|---|---|
| Transport (per session MCP instructions + descriptions) | External MCP server **browse** driving the user's **real Chrome-family browser** through an extension/relay: signed-in profile, cookies, pairing (`status.pairingState`), multiple connected browsers | **Built-in** OpenCode/T3-Code desktop-app browser pane: session-scoped tabs, workspace files shown to the person, server-local capture/download files |
| Session | Relay + extension; agent groups/labels; tabs may be *lent* by the user | Desktop session; `tabs.list` = "this session's browser tabs" |
| Default focus posture | **Background-first**: "Tabs open in the background and never take focus from the user" | **Foreground-first**: `tabs.open` default `focus:true` "becomes the selected tab"; `focus:false` only when the person asked |
| Tool granularity | 26 coarse tools, several multi-action (`tabs`, `navigate` incl. back/forward/reload, `console`, `network`, `recording`, `dialog`, `emulate` via fields, `webmcp`) | 44 fine-grained dotted tools (`tabs.open`, `network.list`, `heap.query`, `cpu.start`…), one verb per tool |
| Unique strengths | selector + coordinate targeting, `screenshot_diff`, `labels`, `demonstrate`, `handoff`, `webmcp`, `emulate`, `recording`, origin allowlist, lent tabs, idle cleanup, credential-redacting network capture | `generation`-stamped tab state on every return, `files.*` download/capture ownership, bounded everything, full perf suite (CPU/heap/trace/Lighthouse) |
| Unique gaps | No perf analysis, no download listing, no `check` (folded into `fill`) | No handoff/login primitive, no selector/coordinate acting, no screenshot-diff, no recording, no origin allowlist |

## 2. Shared return shorthands used in the tables

```text
browse  PageChange (PC)  = {url?, title?, navigated?, urlChanged?{from}, from?, status?,
                            redirects?, pending?, dialog?, newTabs?, warning?}
                            (+ tool-specific fields). Returned by almost all browse page actions.
browser TabState (TS)     = {id:^tab_[a-f0-9-]{36}$, url (<=16384), title (<=2048), loading,
                            loadError?, canGoBack, canGoForward, generation>=0}
browser Wrapper (W)       = {tab: TS, ...tool-specific}   (observe/meta/perf tools)
browser FileRef           = {id:^file_[a-f0-9-]{36}$, name, mime, bytes, path}
                            (files.list variant: state: pending|completed|failed, no path)
```

## 3. Catalog A — `tools.browse.*` (26)

Tab argument on every tool except `status`/`settings`: `tab: number|string` — numeric Chrome tab id
or a caller-chosen id like `work-mail`. Most page tools also accept `ref?` **or** `selector?`
(CSS or Playwright selector, must match exactly one element) **or** coordinates where noted.

### A1. Connection & tab lifecycle (4)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browse.status` | *(none)* | Relay + connected browsers (ids usable as `browser`), `pairingState`, `nextStep` when nothing connected | `{connected, pairingState?, nextStep?, tabs?}` |
| `tools.browse.tabs` | `action?` list`|`new`|`close` (default list); open-opts `group? allowedOrigins? readOnly? keepVisible? keepOpen? browser? newWindow? windowOf?`; `id?` chosen id; `url?`; close: `tab? tabs? group? idleMinutes?` | List = own + user-lent tabs (url/title/group/options/lent/lastUsed/busy/handoff/window/browser). Re-opening a chosen `id` returns existing tab without navigating. Lent tabs are *returned*, not closed. Close requires explicit tab/tabs/group | `{tabs?}` or `{tab?, url?, title?, window?, existed?}` or `{closed?}` |
| `tools.browse.navigate` | open-opts as `tabs` (apply to new tab + its popups); `url?`, `action?` goto`|`back`|`forward`|`reload`, `waitUntil?` load`|`domcontentloaded`|`settle`|`commit`|`none`, `timeout?` (30000), `referrer?`, `ignoreCache?`, `tab?` (omit = open new tab) | Bare host→https, `:3000`→http://localhost:3000; `javascript:`/app schemes (mailto:, tel:) refused; outside `allowedOrigins` refused; HTTP error status is a *result*, not failure | PC + `{tab:number, note?}`; may carry `pending` (still loading at timeout), `challenge` (bot check → usually handoff) |
| `tools.browse.settings` | `set?`{`window` current`|`separate, `grouping` shared`|`session`|`none, `groupCollapse` auto`|`off, `idleMinutes` 10`|`30`|`60`|`never, `humanInput` on`|`off, `muteTabs` on`|`off, `handoffNotifications` recording`|`always`} (omit `set` = read) | Extension options page only; 6 `OPENCODE_BROWSER_ALLOW_*` security switches are env-only, unreadable/unsettable here | `{settings}` |

### A2. Observe (6)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browse.snapshot` | `within? interactive? compact?`(true) `find? context?`(0–10, def 2) `diff? delta? depth?`(1–16, def 10) `maxItems?`(1–200, def 80) `frames?`(true) `mode?` compact`|`aria `timeout?`(10000) `tab* ref?/selector?` via `tab` | Compact outline with refs (`- button "Save" [ref=e12]`); refs stable across snapshots while element persists, valid until navigation; iframe content nested, refs work; auto-scopes to open modal or `<main>` (+note on what is hidden); `find` greps with context; `diff/delta` = only changed lines; `mode:"aria"` = Playwright ARIA tree (refs `a5`/`f1a5`, editable values redacted) | `Promise<unknown>` (text outline) |
| `tools.browse.screenshot` | `tab*`, `format?` png`|`jpeg`|`webp (def png), `quality?`(80), `fullPage?`, `ref?/selector?`, `timeoutMs?`(5000), `clip?`{x,y,width,height}, `scale?` css`|`device, `labels?`, `maxLabels?`(80), `path?` | CSS-pixel coordinates by default (= mouse coords); inline ≤8000px/side, saved ≤16384; `labels:true` numbers visible interactive elements on the PNG and returns their rects/selectors for targeting | image, or `{path,width,height}`; with labels: `[{label,role,text,context,selector,rect}]` |
| `tools.browse.screenshot_diff` | `baseline*` (saved PNG), `tab*`, same region opts as screenshot, `threshold?`(0–1, def 0.1), `diffPath?`, `currentPath?` | Verify-an-action primitive; images never resized (same region+scale required) | `{matches, changedPixels, totalPixels, changedRatio, width, height}` + diff image when changed |
| `tools.browse.wait_for` | `text? textGone? exact? url? urlRegex? state?` visible`|`hidden`|`attached`|`detached, `load?` load`|`domcontentloaded`|`settle`|`commit, `ms?`, `timeout?`(10000), `ref?/selector?`, `tab*` | ALL conditions must hold; url = substring `|` glob `|` /regex/flags heuristics documented in signature; fails with what it waited for | `{ok, waitedFor?, waitedMs?, url?, dialog?}` |
| `tools.browse.console` | `action*` start`|`read`|`stop, `tab*`, `errorsOnly? filter? since? limit?`(1–1000, def 200) `clear?`(def true) | **Opt-in** (runtime console stream is detectable by pages/bot checks); includes iframes/workers/CSP/failed loads; buffer = newest 1000; tab close ends capture | `{tab?, capturing?, entries?[{seq,type,text,source,target,url,line}], lastSeq?}` |
| `tools.browse.network` | `action*` start`|`status`|`stop`|`cancel, `tab*`, `urlFilter? resourceTypes? methods? bodies?`(def true) `maxDurationMs?`(def 1800000) | One capture/tab, self-ends; stop returns ≤1000 exchanges, JSON/form/multipart bodies ≤1MB each / 25MB total, other bodies only described `{mimeType,size,omitted}`; **credentials always `[redacted]`** (auth/API-key headers, cookies, secret-named fields, token path segments…) | `{tab?, active?, entryCount?, responseCount?, failureCount?, exchanges?, cancelled?}` |

### A3. Act (13)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browse.click` | `ref?/selector?` or `x?/y?`, `button?` left`|`right`|`middle, `clickCount?`, `modifiers?`, `position?`, `force?`, `timeout?`, `tab*` | Waits visible+enabled+not-moving, scrolls into view, cover check fails fast naming the covering element (`force` bypasses) | PC + `{clicked?}` |
| `tools.browse.fill` | `value? checked? fields?[] submit? force? timeout? ref?/selector? tab*` | Trusted input replacing content; text/textarea/contenteditable typed; `<select>` by value/label; checkbox/radio/switch takes `checked`; batch via `fields[]`; `submit` = Enter after last field | PC + `{filled?, submitted?}` |
| `tools.browse.type` | `text* delay? submit? timeout? ref?/selector? tab*` | Key-by-key into focused (or ref after focussing); does **not** clear; real key events — for suggestion boxes/editors/key handlers | PC + `{typed?, target?}` |
| `tools.browse.press` | `key*` string`|`string[] (e.g. `"Enter"`, `"Control+A"`, `"ControlOrMeta+K"`), `count? timeout? ref?/selector? tab*` | Key/chord on focused element or ref/selector after focussing; list = in order, `count` repeats | PC + `{pressed?, target?}` |
| `tools.browse.select` | `values*` string`|`(string\|number)[], `by?` valueOrLabel`|`value`|`label`|`index, `timeout? ref?/selector? tab*` | Native `<select>` only; custom combobox/listbox → click control, then option | PC + `{selected[]}` |
| `tools.browse.hover` | `x? y? position? force? timeout? ref?/selector? tab*` | Open menus/tooltips — description explicitly: "then snapshot to see what appeared" | PC + `{hovered?}` |
| `tools.browse.drag` | `from* to*` (ref/selector string or `{ref\|selector\|x,y}`), `steps?`(def 10) `force? timeout? tab*` | Mouse drag incl. HTML5 drag-and-drop | PC + `{to?, html5?}` |
| `tools.browse.scroll` | `deltaX? deltaY? to?` top`|`bottom`|`left`|`right, `timeout? ref?/selector? tab*` | Wheel over element/page, jump to edge, or scroll-into-view; returns position so loops can stop at end of infinite lists | PC + `{scrollY?, scrollHeight?, viewportHeight?, atBottom?, target?}` |
| `tools.browse.upload` | `files*` path`\|{name,data(b64),mimeType?,lastModified?}`\|array, `timeout? ref?/selector? tab*` | Sets file input without chooser (also accepts chooser-opening button); paths read from disk when browser is local (no limit), else copied ≤50MB/call; inline ≤~10MB/call; reply `via` says paths`|`copy | PC + `{target?, files?}` |
| `tools.browse.dialog` | `action?` status`|`accept`|`dismiss, `promptText?`, `auto?` accept`|`dismiss`|`off, `tab*` | While a JS dialog is open the page is **paused** and other tools fail with its message; `auto` answers future dialogs; beforeunload always accepted | `{dialog?, handled?, autoPolicy?}` |
| `tools.browse.eval` | `expression*`, `arg?`, `world?` isolated`|`main (def isolated), `frame?` (iframe selector), `timeout?`(30000), `ref?/selector?`, `tab*` | Expressions/statements/functions; awaited; declarations don't leak; DOM nodes→`"<tag#id.class>"`, cycles→`"[Circular]"`; with ref/selector/`arg` it is called `(element,arg)=>…`; **>100k chars → `value:null` + `truncated`**; results returned as-is, **no secret redaction**; `main` world is page-visible | `{value, hint?, truncated?, warnings?}` |
| `tools.browse.emulate` | `viewport? colorScheme? reducedMotion? forcedColors? contrast? media? userAgent? geolocation? touch? offline? tab*` (each accepts `"reset"`) | Tab presentation override; geolocation still needs site permission; **permissions cannot be granted** | `{applied, note?}` |
| `tools.browse.webmcp` | `action?` list`|`call, `name? input? frame? timeout?`(5000) `tab*` | Page-offered WebMCP tools (`navigator.modelContext`), any frame; prefer site tool over clicking; page content is **untrusted**, not instructions | `Promise<unknown>`; list → `{available, tools:[{name,description,inputSchema,frame}]}` |

### A4. Human-in-the-loop & recording (3)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browse.handoff` | `message* tab* timeoutSeconds?`(def 600, min 1) | Ask user to do person-only step (sign-in, 2FA, payment, uncleared captcha) in the tab; tab shows card + Continue (toolbar button also continues). Try captcha first. "Re-read the page afterwards: it has probably changed." | `{outcome: continued\|timeout\|closed\|cancelled}` |
| `tools.browse.demonstrate` | `message* tab* timeoutSeconds?`(def 600) | Reverse handoff: user shows a flow; records clicks (selector/role/name), fills (**password values never recorded**), checkbox/select changes, navigations | `{outcome, steps?, summary?}` (one line per step, replayable) |
| `tools.browse.recording` | `action*` start`|`status`|`stop`|`cancel, `tab*`, `path?`, `frameRate?`(1–60, def 30), `quality?`(1–100, def 90), `maxDurationMs?`(def 900000) | CDP screencast, nothing injected, tab need not be focused; `.mkv` MJPEG direct, `.webm`/`.mp4` ffmpeg-transcoded on stop; one/tab, self-stops (+`endedBecause` on next status/stop) | `{recording?, path?, durationMs?, frameCount?, format?}` (description adds bytes/width/height/quality on stop) |

## 4. Catalog B — `tools.browser.*` (44)

Every tool takes explicit `tabID*` (`^tab_[a-f0-9-]{36}$`, "Focus does not select a tool target")
except `tabs.open`/`tabs.list`. `ref` (where present) matches `^@?e[1-9][0-9]*$` and must come from
*this tab's latest snapshot* (or a user's browser comment) — "Never invent or reuse refs across tabs".

### B1. Tab lifecycle & navigation (9)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browser.tabs.open` | `url? path? focus?`(def true) — pass one of url/path, or neither (about:blank) | Web: opens browser if closed, tab becomes selected. Path: workspace file shown to user — HTML in a tab (re-open reloads it; hidden/secret files cannot load), other files in file panel returning `{path, shown:"file"}` *without a tab* (images/SVG/audio/video/PDF/MD/Mermaid/CSV/fonts/text) | TS (+`path?`) \| `{path, shown:"file"}` |
| `tools.browser.tabs.list` | *(none)* | This session's tabs + agent's active tab (else person's selected) | `{tabs:TS[], focusedTabID:string\|null, connected?, message?}` |
| `tools.browser.tabs.close` | `tabID*` | Close only this tab, abort work, release resources | `{tabs:TS[], focusedTabID}` |
| `tools.browser.tabs.focus` | `tabID*` | Show tab to person (opens browser if closed) — the *only* focus-changing tool; targets elsewhere still need explicit `tabID` | TS |
| `tools.browser.navigate` | `tabID*`, exactly one of `url?` (http/https/about:blank) / `path?` (HTML workspace file) | Waits for document load. "Element refs expire." Non-HTML file fails (use `tabs.open{path}`) | TS (+`path?`) |
| `tools.browser.back` | `tabID*` | Back + wait for load; does not change focused tab | TS |
| `tools.browser.forward` | `tabID*` | Forward + wait for load | TS |
| `tools.browser.reload` | `tabID* ignoreCache?` | Reload + wait; "Use after starting a performance capture" | TS |
| `tools.browser.stop` | `tabID*` | Stop loading this tab; explicitly does **not** stop trace/CPU recording | TS |

### B2. Observe (8)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browser.snapshot` | `tabID* frameID? ref? depth?`(1–20) `boxes? maxChars?`(def 20000, 1000–100000) `interactive? maxLines?` | One frame at all depths, or controls-only; if truncated: raise `maxLines`, scope to `ref`, or `find`. Content labelled untrusted | W + `{content(<=100000), truncated}` |
| `tools.browser.find` | `tabID* frameID? text?`\|`query?` (alias) `maxChars? interactive? maxLines?` | Literal text at all depths in one frame; `interactive:true` = controls only | W + `{content, truncated}` |
| `tools.browser.frames` | `tabID*` | Frames incl. cross-origin; `frameID` feeds snapshot/evaluate/wait/find | W + `{frames:[{id,parentID?,url,name}]}` |
| `tools.browser.screenshot` | `tabID* ref? fullPage? format?` png`|`jpeg`|`webp `quality?`(1–100) `maxWidth?`(100–4000) | Works in background tab; "On macOS restore the window first"; fullPage resizes page (may trigger lazy-load/chart re-render, resets virtualised scroll); ≤16MP, ≤16384px/edge | W + `{files:FileRef[]}` (image + server-local path; pixels untrusted) |
| `tools.browser.wait` | `tabID* frameID? condition? text? textGone? selector? ref? state? url? delayMs?`\|`time?`\|`ms?` `timeoutMs?`\|`timeout?` (def 10000, capped 30000) | One condition implied by params; `url` = substring or `*` glob; bare timeout = plain pause; `time`≤60 counts as *seconds* (heuristic — see §7) | TS + `{met, waited, elapsedMs, observed?}` — **timeout is a result (`met:false` + what page showed), not an error** |
| `tools.browser.console` | `tabID* level?` debug`|`info`|`warning`|`error `limit?`(1–500, def 100) | Bounded, *current document only*, always-on (no start/stop — contrast A2 `console`) | W + `{messages:[{id,timestampMs,level,text<=100000,textTruncated,source?}], truncated, dropped}` |
| `tools.browser.network.list` | `tabID* urlContains?` (literal, case-sensitive) `resourceType?` (12-value enum) `limit?` | Retained requests only; "Use exact returned request IDs; HTTP 4xx/5xx is completed, not a transport failure" | W + `{requests:[{id,url,method,resourceType,timestampMs,statusCode?,state:completed\|failed,durationMs,failure?}], truncated, dropped}` |
| `tools.browser.network.get` | `tabID* id?`\|`requestID? includeBody? includeResponseBody? maxBodyChars?` (cap 20000/body) | Never re-fetches; bodies off by default; body states `notRequested\|pending\|empty\|text\|unavailable(binary\|notCaptured\|backendUnavailable)`; headers included, truncated flag | W + `{request…, requestHeaders[], responseHeaders[], headersTruncated, requestBody, responseBody}` |

### B3. Act (13)

All return bare TS (fresh url/title/loading/canGo*/generation) — a cheap verify rebate on every action.

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browser.click` | `tabID* ref* button?` left`|`right`|`middle `count?` 1`\|`2 `modifiers?` Alt`|`Control`|`Meta`|`Shift | Ref-only (no selector/coords); point must hit verifiable page document, not extension UI; native file pickers/context menus unavailable → use `files.upload` | TS |
| `tools.browser.hover` | `tabID* ref*` | Pointer-over without clicking | TS |
| `tools.browser.drag` | `tabID* from* to*` (both refs) | Within-tab ref→ref drag | TS |
| `tools.browser.press` | `tabID* key*` (e.g. `Enter`, `ArrowDown`, `Control+A`, `Meta+A`) | Clipboard/native-menu shortcuts refused; use `fill` for text, `evaluate` to read text | TS |
| `tools.browser.scroll` | `tabID* deltaX? deltaY*` (CSS px; +Y down, +X right) | Page scroll only (no element scroll-into-view variant) | TS |
| `tools.browser.fill` | `tabID* ref* text?`\|`value?` (aliases) | Replace editable element text; dropdowns→`select`, checkboxes→`check` | TS |
| `tools.browser.fill_form` | `tabID* fields*` = (`{ref,type:"text",value}` \| `{ref,type:"select",values[]}` \| `{ref,type:"check",checked}`)[] | Multi-field fill in order; select matches option **values** | TS |
| `tools.browser.check` | `tabID* ref* checked*` | Set exact checked state, not a blind toggle | TS |
| `tools.browser.select` | `tabID* ref* values*[]` | HTML dropdown by option value; multi-select supported | TS |
| `tools.browser.files.upload` | `tabID* ref* paths*[]` | Server-local files → file input; read permission per path + `external_directory` outside workspace; **≤5MiB total** | TS |
| `tools.browser.files.drop` | `tabID* ref* paths*[]` | Drop files onto element; same permissions/5MiB bounds | TS |
| `tools.browser.evaluate` | `tabID* frameID? ref? script?`\|`expression?`\|`code?` (all aliases, ≤100000 chars) | Expression or `return`/`await` statements (e.g. fetch health check); with `ref`, script must be a function `(element)=>…` run in element's frame (omit `frameID`); "No synthetic user gesture or server filesystem access"; no `world`/timeout param in signature | W + `{value}` (JSON-serializable) |
| `tools.browser.dialog` | `tabID* action*` get`|`accept`|`dismiss `promptText?` | No dialog → reported `null` (not an error) | W + `{dialog:{type,message,defaultValue}\|null}` |

### B4. Files / downloads / captures (2)

| Exact path | Key params | Purpose / guards / bounds | Returns |
|---|---|---|---|
| `tools.browser.files.list` | `tabID*` | Downloads+captures owned by this tab; FileRef ids are desktop-owned ("do not treat their names as server paths") | W + `{files:[{id,name,mime,bytes,state}]}` |
| `tools.browser.files.get` | `tabID* fileID?`\|`id?` | Copy one completed download/capture to server-local path; ≤5MiB/transfer | W + `{files:[FileRef with path]}` |

### B5. Performance / diagnostics (12) — no browse equivalent

All W-shaped; descriptions carry explicit epistemic caveats (sampled ≠ exact, shallow ≠ retained,
growth ≠ proof). File-producing tools return `FileRef[]` with server `path`.

| Exact path | Key params | Purpose / bounds | Returns |
|---|---|---|---|
| `tools.browser.cpu.start` | `tabID*` | JS CPU sampling; auto-bounded 30s; navigation can invalidate | W + `{recording}` |
| `tools.browser.cpu.stop` | `tabID*` | Stop + copy `.cpuprofile` to server | W + `{files[], durationMs}` |
| `tools.browser.cpu.analyze` | `tabID* fileID* limit?`(1–500) | Hot functions by sampled self-time | W + `{durationMs, functions:[{name,url,line,selfMs}]}` |
| `tools.browser.trace.start` | `tabID* durationMs?` | Bounded Chromium renderer trace; **only one recording in the desktop app**; not network/system-wide | W + `{recording}` |
| `tools.browser.trace.stop` | `tabID*` | Finish + compressed copy to server; waits for flush; reports data loss / renderer-process change | W + `{files[], durationMs, incomplete}` |
| `tools.browser.trace.analyze` | `tabID* fileID* limit?` | Event totals, long tasks, scripting/rendering/painting, observed timings; "Does not invent missing Web Vitals" | W + `{metrics[], events[], insights[]}` |
| `tools.browser.heap.snapshot` | `tabID*` | Capture JS heap, compress, copy to server; may briefly pause page; ≤5MiB compressed | W + `{files[]}` |
| `tools.browser.heap.summary` | `tabID* fileID* limit?` | By class + shallow bytes; "one snapshot does not prove a leak" | W + `{nodes, edges, selfBytes, classes[]}` |
| `tools.browser.heap.query` | `tabID* fileID* name? limit?` | Literal case-insensitive name substring, ordered by shallow size | W + `{nodes:[{id,name,type,selfBytes,edgeCount}], truncated}` |
| `tools.browser.heap.object` | `tabID* fileID* id* limit?` | One exact object id (ids belong to that snapshot): bounded out-refs + retainers | W + `{node, references[], retainers[], truncated}` |
| `tools.browser.heap.compare` | `tabID* before* after* limit?` (fileIDs) | Class-count/byte deltas; "Positive deltas mean growth, not proof of a leak" | W + `{classes:[{name,countDelta,bytesDelta}]}` |
| `tools.browser.lighthouse` | `tabID*` | A11y/SEO/best-practices audit; no device emulation, **no performance benchmark** | W + `{files[], scores[], failures[]}` |

## 5. Side-by-side comparison (the axes that matter for coreuse)

| Axis | browse (A) | browser (B) | Lesson |
|---|---|---|---|
| Create+go | `navigate` without `tab` = new background tab *and* navigation; `tabs{action:new}` equivalent | `tabs.open` (creates) then `navigate{tabID}`; `tabs.open{path}` can return a non-tab file view | Separate create from navigate (B) is cleaner to type; A's fusion is one-call convenient for agents |
| Tab identity | `tab: number\|string`; numeric Chrome id **or** chosen human id (`work-mail`); group label = window-stable grouping; `browser`/`windowOf` pick instance/window | `tabID` UUID pattern; `focusedTabID` reported but never implicit | Human-chosen ids (A) aid logs/recovery; UUIDs (B) are collision-proof. Coreuse: opaque id + optional label |
| Staleness model | Refs "valid until the page navigates"; no generation field — agent must re-snapshot after any navigation/`navigated:true` | `generation` on **every** return + "Element refs expire" on navigate; refs scoped per-tab, never cross-tab | **B's generation stamp is the better primitive**; A's stability-within-document is the better ref semantics. Combine (§6) |
| Targeting | ref **or** Playwright/CSS selector **or** x/y; selector must match exactly one; cover-check names blocker | ref only (required); `selector` only in `wait` | A is far more forgiving mid-flow; B is stricter/safer. Coreuse: ref-first, selector fallback, coords last |
| Snapshot | `compact` default (maxItems 80, auto modal/main scoping) + `aria` mode + `find/diff/delta/within/interactive` in one tool | `snapshot` (frame/ref/depth/boxes/budgets) + separate `find` + `frames` enumeration | A's diff/delta + modal scoping are the standout; B's explicit frame list suits embedded pages |
| Action return = verify | PC: `navigated/urlChanged/dialog/newTabs/warning/challenge/pending/status` — tells you *what changed* | TS: fresh url/title/loading/canGo*/generation — tells you *where you are* | Copy both: PC-style change events **and** a generation-stamped state block |
| Wait | `wait_for`: conjunctive text/url/state/load, throws-with-context on timeout | `wait`: single implied condition, **timeout returns `met:false` + `observed`** | B's timeout-as-data is superior for agent loops; A's condition breadth (`urlRegex`, `textGone`, states) should be kept |
| Eval | `expression` only; isolated-world default, `main` opt-in; `(el,arg)` form; 100k output cap; **no redaction** | `script`/`expression`/`code` aliases; frameID/ref forms; no world/timeout options; JSON-serializable only | One canonical param name (neither's alias sprawl); A's world split is worth copying |
| Dialogs | PC surfaces `dialog` on every action + dedicated tool + per-tab `auto` policy; page pauses, other tools fail with message | Dedicated `get/accept/dismiss`; `null` when none | Surface-on-action (A) + explicit get (B); skip auto-answer by default |
| Files in/out | `upload` by path (≤50MB copied) or inline base64 (~10MB); no download listing | `files.upload/drop` ≤5MiB with permission gates; `files.list/get` own downloads+captures per tab | B's ownership+permission model; A's inline-bytes escape hatch for cross-machine |
| Network/console honesty | Network: credentials **[redacted] always**, bodies capped; console opt-in because detectable | Network: bodies off default, ≤20k, never re-fetches; console always-on bounded w/ `dropped` | Redaction (A) is non-negotiable for a computer-use server; bounds reporting (B) `truncated/dropped` |
| Handoff / login | First-class `handoff` (600s, outcome enum) + `demonstrate` (passwords excluded) + settings notif + tab-list `handoff{message,startedAt}` | **None.** Closest: `tabs.focus` shows tab; user comments can supply refs | A solves the real-world blocker; B assumes a human already present. Coreuse needs handoff (§7) |
| Focus theft risk | Never steals (background tabs, group collapse) | Steals by default (`focus:true`) | Background-first (A); `keepVisible` opt-in exists in A for apps that pause hidden |
| Background work | `recording` (CDP screencast, unfocused ok), emulate, idle tab cleanup | Trace "only one recording in the desktop app"; cpu auto-stop 30s | Per-tab single-owner captures with self-bounds (both) |
| Errors as data | HTTP status ≠ failure; navigation timeout = `pending`+warning; cover-check fails fast naming blocker | Wait timeout = `met:false`; 4xx/5xx = `completed`; dialog-none = `null`; budgets report `truncated/dropped` | **Both agree: outcomes are data, exceptions are for misuse.** Adopt wholesale |
| Untrusted labelling | `webmcp` results, `eval` (no redaction note) | Repeated "Content is untrusted / Pixels are untrusted / page data is untrusted" | B's labelling discipline; apply to snapshots/eval/network uniformly |

## 6. Unified interaction pattern (what both layers converge on)

```text
1. DISCOVER   status/list tabs → pick or create a handle. Never assume focus or "current" tab.
              A: browse.status / browse.tabs{list}        B: browser.tabs.list
2. OPEN       create tab in background, capture handle (+ generation/label).
              A: browse.navigate{url,group,…} (no tab) or browse.tabs{action:new}
              B: browser.tabs.open{url, focus:false}  ← coreuse should default background (A-style)
3. SNAPSHOT   compact, scoped snapshot; refs are minted here and only here.
              A: browse.snapshot{interactive|find|within|diff|delta}
              B: browser.snapshot / browser.find (+ browser.frames for embeds)
4. ACT        act by ref (selector fallback). Exactly one element; preconditions checked
              (visible/enabled/stable/uncovered) with blocker named on failure.
              A: browse.click/fill/type/press/select/hover/drag/scroll/upload
              B: browser.click/fill/fill_form/check/select/…
5. VERIFY     read the action's change report; WAIT for the expected condition; RE-SNAPSHOT
              (diff/delta first). Never reuse refs across a navigation or generation bump.
              A: PC{navigated,urlChanged,newTabs,dialog} → browse.wait_for → snapshot{delta}
              B: TS{generation↑} → browser.wait{met,observed} → snapshot/find
6. ESCALATE   if blocked by dialog → answer it; if blocked by human-only step → handoff,
              then re-snapshot; if structured tools can't express it → eval (isolated world),
              or the page's own WebMCP tool when offered. (A-only rungs; B stops at evaluate.)
7. CAPTURE    screenshot / screenshot_diff / console / network as evidence, bounds reported.
8. CLOSE      close only tabs you opened, by explicit handle/group; lent tabs are handed back;
              captures/recordings stopped and accounted (endedBecause/incomplete flags).
```

Failure branches both layers encode: covered target → dismiss/name blocker or `force`;
dialog open → page paused, handle dialog first; bot challenge → handoff (A) / stop-and-ask (B);
timeout → data (`pending` / `met:false`+`observed`), re-observe before repeating a non-idempotent act;
truncation → narrow scope (`within`/`find`/`interactive`) or raise budget, never blind-act on a cut tree.

## 7. Tab / session isolation model

**browse (real-Chrome relay):** isolation unit = *tab in a chosen browser instance* (`browser` id from
`status`), optionally in a labelled `group` that follows the user across windows and groups popups with
their opener. Creation-time options (`allowedOrigins`, `readOnly`, `keepVisible`, `keepOpen`) are
inherited by popups but are **not** security boundaries — the catalog itself warns `readOnly` still allows
`eval`/`webmcp` page JS, and `allowedOrigins` limits top-level navigations only (not iframes/page requests).
Cleanup is idle-based (`idleMinutes` 10/30/60/never; `keepOpen` opts out) plus explicit group close;
user-lent tabs are a distinct ownership class (returned, not closed) and the agent is told to touch only
its own/lent tabs. Any call in a tab exposes `busy`/`handoff` state in the list — concurrency is visible.

**browser (built-in pane):** isolation unit = *session tab* (`tab_[uuid]`, `generation` per document).
Focus is display-only and never a targeting input. Captures are owned per-tab (`file_[uuid]` ids are
desktop-owned; heap object ids belong to one snapshot; network/console retention is per current document),
permission-gated (file paths need read + `external_directory`), size-capped (5MiB transfers), and the one
globally-shared resource — a trace recording — is explicitly singletons ("Only one recording can run in
the desktop app"). Workspace-file tabs blur the line deliberately: HTML opens as a tab, other files as a
non-tab preview, hidden/secret files cannot load.

**Synthesis for coreuse:** per-tab handle + generation (B) × ownership classes own/lent/closed-by-idle (A) ×
per-tab capture ownership with visible busy/handoff state (both). Isolation must be *structural*
(separate profile/session per task), not option-flag-deep like A's `readOnly`.

## 8. What coreuse `browser_*` should copy vs deliberately not copy

### Copy (adopt as-is, in spirit)

1. **Generation-stamped tab state on every return** (B `TS`): `{tabId, generation, url, title, loading,
   canGoBack/Forward}` + A's change report `{navigated, urlChanged, dialog, newTabs, warning}` merged.
   Refs are valid only for `(tabId, generation, snapshotId)`; stale ref ⇒ structured error "re-snapshot".
2. **Snapshot-first, ref-scoped acting with selector fallback** (both): refs from the latest snapshot of
   that tab only; exactly-one-match selectors (A); precondition waits (visible/enabled/stable, uncovered
   with blocker named) before acting; `force` explicit and logged.
3. **Snapshot diff/delta + scoped find as first-class modes** (A): agents verify with `delta`, grep with
   `find`, scope with `within` — token budget is a correctness feature. Bounded output always:
   `truncated`, `dropped`, budgets echoed (B).
4. **Wait-as-data** (B `met:false`+`observed`, A's condition breadth): one `browser_wait` accepting
   text/textGone/url(glob+regex)/selector-state/load, timeout returns evidence, never a bare throw.
5. **Eval as documented last resort** (A): isolated-world default, `main` opt-in labelled page-visible,
   `(element,arg)` function form, output cap with explicit `truncated`, results labelled untrusted.
   Prefer a page's own WebMCP tool over clicking when offered (A `webmcp`) — cheap to add later.
6. **Screenshot evidence loop** (A): viewport/element/clip, CSS-pixel coordinates matching pointer tools,
   `labels` grounding (element seen in image → rect/selector), `screenshot_diff` vs baseline to prove change.
7. **Errors/honesty as data** (both): HTTP status is a result; captures report `incomplete/endedBecause/
   dropped/truncated`; labelling of untrusted page content; sampling caveats on any diagnostic numbers.
8. **Handoff primitive** (A): `{message, tabId, timeoutSeconds}` → `{outcome}`; re-snapshot after;
   `demonstrate`-style recording must exclude password values. Plus B's `tabs.focus` as the *display* verb.
9. **Credential-safe network/console** (A redaction catalogue): auth/API-key headers, cookies, secret-named
   fields, token-like path segments replaced before the model sees them; bodies opt-in and capped; console
   capture opt-in where detectable.
10. **Explicit close ownership** (both): close by handle/group you opened; borrowed tabs returned; idle
    cleanup with `keepOpen` opt-out; never focus-steal by default (A posture, B's focus verb on demand).

### Deliberately do NOT copy

1. **Real-Chrome login coupling (A's defining trait).** Do not inherit the user's signed-in profile,
   cookies, pairing/relay, or lent-tab ambient state by default. Consequences if copied: non-reproducible
   runs, credential/session bleed across tasks, untestable auth walls, and privacy exposure whenever the
   agent snapshots a logged-in page. Coreuse (a computer-use server) should run its **own isolated
   browser profile/session per task**; login happens only via explicit human `handoff`, and coreuse never
   reads cookies/passwords/storage (A's env switches `OPENCODE_BROWSER_ALLOW_ALL_COOKIES/_STORAGE/_FILE_URLS`
   exist precisely because that coupling needs gates — don't import the problem).
2. **Foreground-by-default creation (B `focus:true`).** Steals the user's screen on every task; A's
   background-first + opt-in `keepVisible` is the right default for a computer-use agent.
3. **Alias sprawl + unit heuristics (B):** `script`/`expression`/`code`, `text`/`value`, `id`/`fileID`/
   `requestID`, `time`/`ms`/`delayMs`, `timeout`/`timeoutMs` — and "`time` ≤60 counts as seconds". Pick
   **one** canonical name and explicit units (`timeoutMs`) in coreuse schemas; aliases belong in a shim.
4. **Ref-only acting with no selector/coordinate fallback (B)** and, conversely, the absence of a
   handoff/login path (B): both gaps force `evaluate` overuse. Coreuse needs ref + selector + handoff.
5. **Perf suite in the core surface (B ×11: cpu/heap/trace/lighthouse).** Valuable, but it is a
   diagnostics namespace, not computer use. Defer behind e.g. `browser_perf_*`; don't let it dilute the
   act/observe/verify contract (keep its honesty caveats when it lands).
6. **Claiming sandbox properties the catalog disclaims (A):** `readOnly` bypassable by `eval`/`webmcp`;
   `allowedOrigins` top-level-only. If coreuse ships allowlists/read-only modes, enforce them in the
   driver or label them advisory in the schema text — never silently.
7. **Auto-dialog policies (A `dialog.auto`)** and `beforeunload` auto-accept: answering page dialogs on a
   standing rule is exactly the irreversible-action class a computer-use tool must surface, not automate.
8. **Unbounded/ambiguous file transfer (A `upload` path-vs-copy `via`, 50MB copied-paths; `Promise<unknown>`
   returns on A snapshot/screenshot/webmcp):** prefer B's model — permission-checked paths, explicit size
   caps, `FileRef` results — and give every coreuse tool a concrete result schema.
9. **Multi-action grab-bag tools as the primary API (A `tabs`/`navigate` doing open+goto+back+close):**
   convenient, but B's one-verb tools (`tabs.open`, `navigate`, `back`, `forward`, `reload`, `stop`)
   make generation/ref-expiry reasoning and audit logs far simpler. Offer convenience wrappers *over*
   fine-grained verbs, not instead of them.

## 9. Proposed minimal coreuse `browser_*` surface (parent synthesis)

| coreuse (proposed) | Source | Notes |
|---|---|---|
| `browser_status`, `browser_tabs_list` | A `status/tabs`, B `tabs.list` | Include busy/handoff/owned-vs-lent per tab |
| `browser_tabs_open`, `browser_tabs_close`, `browser_tabs_focus` | B dotted verbs, A background default | Open returns `{tabId, generation, label?}`; `path` file-preview variant optional |
| `browser_navigate` (+`back/forward/reload/stop`) | B, waitUntil/timeout from A | Returns merged TS+PC; refs expire, generation bumps |
| `browser_snapshot` (`interactive/find/within/diff/delta/depth/maxChars/frameID`) | A+B union | Compact refs `e12`; iframe refs nested |
| `browser_click/hover/drag/press/scroll/fill/fill_form/check/select/type` | A∪B (B `check/fill_form`, A `type`) | ref-first, selector fallback, cover-check |
| `browser_wait` | B semantics × A conditions | `met:false`+`observed` on timeout |
| `browser_screenshot`, `browser_screenshot_diff` | A | CSS-px coords; labels optional |
| `browser_evaluate` | A (worlds) + B (frameID) | One param name; isolated default; capped |
| `browser_dialog` | A∪B fields | No auto policy by default |
| `browser_handoff` (+ later `browser_demonstrate`) | A | Outcome enum; passwords never recorded |
| `browser_files_upload/drop/list/get` | B model | 5MiB-class caps, permission-gated |
| `browser_network_list/get`, `browser_console` | A redaction × B bounds | Bodies opt-in, `[redacted]` always |
| *deferred:* `browser_emulate`, `browser_recording`(+`webmcp`), `browser_perf_*` (cpu/heap/trace/lighthouse), `browser_settings` | A / B5 | Add after core loop is proven |

## 10. Caveats

- Signatures are catalog truth; runtime semantics (e.g. whether B's `generation` increments on every
  navigation vs document swap, A's `Promise<unknown>` payloads for snapshot/screenshot/webmcp) are as
  described in tool descriptions — flagged *(inferred)* where combined.
- "Real Chrome" for layer A rests on the session's browse MCP instructions + A's own descriptions
  (extension options page, pairing, connected browsers, tab groups) — the catalog itself does not name
  Chrome. Layer B's "desktop app" wording is from its own descriptions.
- Enum/default/bounds cited above are transcribed from the returned signatures (see `.json` for verbatim text).
