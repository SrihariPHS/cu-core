# coreuse — stack decision (macOS native implementation)

**Decision: Swift 6 (native, SwiftPM) + AppKit / ApplicationServices (AX) +
CoreGraphics (CGEvent) + ScreenCaptureKit, single universal CLI binary,
MCP over stdio. Deployment target macOS 14.0.**

This doc justifies that choice against Go, Python+PyObjC, and Rust
*using only what is actually installed/verified on this machine*, plus
capability fit for the required APIs. Design details: `DESIGN_COREUSE.md`.

## 1. Evidence — what exists on this Mac (verified 2026-12-09)

All rows from executed commands in this session (darwin, arm64):

| Check | Result |
|---|---|
| `sw_vers` / `uname -m` | macOS 26.6.2 (25G83), `arm64` |
| `xcode-select -p` | `/Applications/Xcode.app/Contents/Developer` (Xcode **27.2**) |
| `swift --version`, `swiftc --version` | Apple Swift **6.4.2**, target `arm64-apple-macosx26.0` |
| SDK | `MacOSX27.2.sdk`; frameworks present: `Accessibility`, `AppKit`, `ApplicationServices/HIServices (AXUIElement.h)`, `CoreGraphics (CGEvent.h)`, `ScreenCaptureKit (SCScreenshotManager.h)` |
| `clang --version` | Apple clang 21.0.0 (via Xcode) |
| `go version` | **not found** — not in PATH, not `/opt/homebrew/bin/go`, not `/usr/local/go/bin/go`. Homebrew 7.0.20 exists but Go is not installed in it |
| `rustc --version`, `cargo --version` | **not found** — no `~/.cargo/bin/rustc|cargo`, nothing in `/opt/homebrew/bin` |
| `python3 --version` | **3.9.6** — Xcode's `/usr/bin/python3` → `/Applications/Xcode.app/.../Python3.framework` (old, EOL-lineage) |
| `import objc`, `import Quartz` (PyObjC) | `ModuleNotFoundError` — **PyObjC absent** |
| `python3.12/3.13`, `/opt/homebrew/bin/python*` | absent (no brew Python). `uv` **is** present (`/opt/homebrew/bin/uv`) — could fetch a modern CPython venv, but that's a new runtime to provision + PyObjC wheels to install |
| `node --version` | v22.18.0 (`~/.local/bin/node`) — present, but Node has no native AX/CGEvent bindings (would need a native addon = Swift/ObjC anyway) |
| Incumbent `~/.local/bin/munim-computer-use` | 2.8 MB, **universal x86_64+arm64**, Developer ID *Sheehan Munim (6T5J6U2UVT)*, hardened runtime 14.0, `Identifier=munim-computer-use`, `Info.plist=not bound`; `spctl`: valid signature, "rejected (does not seem to be an app)" — normal for a bare CLI tool, and it works |
| `security find-identity -v -p codesigning` | **0 valid identities** → local builds are ad-hoc only until a Developer ID cert is installed |
| `codesign`, `xcrun notarytool`, `stapler` | all present |
| Live probe 1 (`swiftc` + ApplicationServices/ScreenCaptureKit/AppKit) | compiled & ran: `AXIsProcessTrusted()=true`, 8 running regular apps enumerated via NSWorkspace, `SCScreenshotManager` type resolves |
| Live probe 2 (AX walk of Terminal + CGEvent unicode) | compiled & ran: 2 AX windows, title read, children roles `AXSplitGroup`/`AXButton` with `AXPress` actions; `CGEvent.keyboardSetUnicodeString` accepted (C name is Swift-obsoleted — use the instance method) |

Header facts relied on (SDK 27.2):

- `SCScreenshotManager.captureImage(contentFilter:configuration:completionHandler:)`
  — `API_AVAILABLE(macos(14.0))`; `captureImage(in:)` — macOS 15.2+;
  `captureScreenshot(...)` — macOS 26.0+. → code to the 14.0 surface.
- `CGWindowListCreateImage` — `SCREEN_CAPTURE_OBSOLETE(10.5, 14.0, 15.0)`
  in `CGWindow.h`. Image capture via CGWindowList is finished; listing
  (`CGWindowListCopyWindowInfo`) is unaffected.
- `CGEventPost` deprecated in favour of `CGEventPostToPid` (CGEvent.h).
- `NSWorkspace.openApplicationAtURL(configuration:completionHandler:)`
  macOS 10.15+; `launchApplication*` deprecated since 11.0.
- `AXUIElementCreateApplication`, `AXUIElementCopyActionNames`,
  `kAXTrustedCheckOptionPrompt` all present in `HIServices/AXUIElement.h`.

## 2. Decision matrix

Scoring: ● strong / ◐ workable-with-cost / ○ weak-or-absent, **on this
machine today**, for *this* job (AX tree, CGEvent posting, ScreenCaptureKit,
stdio MCP, TCC-stable identity).

| Criterion (weight) | Swift native (chosen) | Go | Python + PyObjC | Rust |
|---|---|---|---|---|
| Toolchain present, zero install | ● Swift 6.4.2 + Xcode 27.2 verified | ○ `go` absent (brew install needed) | ◐ 3.9.6 present but PyObjC absent; `uv` could bootstrap a venv (network + wheels) | ○ `rustc/cargo` absent (rustup needed) |
| AX API access (`AXUIElement*`) | ● First-party `ApplicationServices`/HIServices, Swift-imported | ○ cgo hand-bridging of C structs/callbacks | ◐ PyObjC wraps it, but AX callback/return-code idioms are lossy and version-fragile | ◐ manual FFI via `objc2`/core-foundation crates; no batteries-included AX types |
| CGEvent keyboard/mouse | ● `CGEventPostToPid`, `keyboardSetUnicodeString` native (probed) | ○ same cgo problem | ◐ Quartz bindings exist (once PyObjC installed) | ◐ FFI, same as AX |
| ScreenCaptureKit (`SCScreenshotManager`, async ObjC blocks) | ● async/await bridge trivial; 14.0 API verified | ○ cgo + block-lifetime hazards | ◐ pyobjc-framework-ScreenCaptureKit exists but trails SDK releases; macOS 26 APIs lag | ◐ `objc2-screen-capture-kit` crates lag SDK; completion-block bridging is fiddly |
| TCC identity stability | ● Grant binds to signed binary; matches munim precedent (Developer ID bare binary) | ◐ binds to Go binary signature too — but unsigned/cgo builds churn | ○ Grant binds to the *interpreter* (e.g. `/opt/homebrew/bin/python3.x` or uv venv python) — every venv/interpreter change re-prompts; bundled-app workarounds are heavy | ◐ same binary-signature story as Go |
| MCP stdio server impl | ● Foundation JSONSerialization/Codable; no deps needed | ● excellent stdlib JSON + goroutines | ● trivial (json + threads) | ◐ serde_json fine; async runtime choice adds surface |
| Concurrency story vs GUI thread rules | ◐ Swift 6 actors/MainActor fit, but `AXUIElementRef` non-Sendable needs `@preconcurrency` confinement (§4 of design) | ◐ goroutines easy; calling GUI APIs off-main has same hazards, less type help | ○ GIL + PyObjC thread rules are the worst fit for main-thread-affine AppKit | ◐ Sendness is explicit (good) but the FFI unsafe surface is large |
| Build/sign/notarize path | ● `swift build -c release` → `codesign`/`notarytool` (all present); munim proves the shape | ◐ cross-compile fine; signing same codesign dance | ○ notoriously messy: interpreter + frameworks signing, notarizing a venv | ◐ cargo + codesign fine once toolchain installed |
| Runtime footprint / startup | ● single binary ~3 MB class (munim: 2.8 MB), instant start | ● single static binary | ○ interpreter + PyObjC frameworks, seconds-class cold start in venvs | ● single binary |
| Maintenance risk on this OS (macOS 26/27 SDK churn) | ● Apple ships Swift+SDK together; header-check each Xcode bump | ◐ cgo bindings rot silently against new SDKs | ○ PyObjC on a 3.9.6 system Python + macOS 26 = highest rot risk | ◐ crates pin old SDK assumptions |

**Totals (●=2, ◐=1, ○=0): Swift 18 · Go 7 · Python 8 · Rust 8.**
Swift wins outright; the runner-up gap is not close because Go and Rust
start from *absent toolchain* and still need cgo/FFI for every macOS API
that is the entire product. Python's score is propped up by MCP ease,
which is the *least* differentiating criterion, and it loses decisively
on TCC identity — the single most operationally painful axis for a
computer-use server (re-granting Accessibility to a new Python binary
after every venv rebuild is a known footgun).

## 3. Why the losers lose here (specifically)

**Go** — No toolchain installed (verified). Even after `brew install go`,
AX/CGEvent/ScreenCaptureKit require cgo: manual `C.AXUIElementRef`
lifetime management, block-based async completion handlers crossing the
cgo boundary, and no type safety on the exact APIs (AX attribute strings,
CGEvent flags) where typos are runtime-silent. Go's strengths (static
binary, goroutines, JSON) are real but buy nothing the job is bottlenecked
on — the bottleneck is macOS API surface, where Go is weakest.

**Python + PyObjC** — System Python is 3.9.6 with **no PyObjC**
(verified `ModuleNotFoundError`). `uv` could fetch a modern CPython +
`pyobjc-core`/`pyobjc-framework-ScreenCaptureKit`, but then: (a) TCC
grants attach to the interpreter binary, so switching venvs/versions
re-prompts for Accessibility *and* Screen Recording; (b) AppKit's
main-thread/runloop rules fight Python threading (the GIL makes the
"serial AX queue + async screenshot" design awkward); (c) shipping =
vendoring an interpreter + frameworks and signing all of it, vs. one
3 MB binary. Correct for prototyping a probe in an afternoon; wrong
foundation for the durable server.

**Rust** — No `rustc`/`cargo` installed (verified). `objc2` + crates can
reach every API, and memory safety is attractive, but AX/ScreenCaptureKit
bindings are hand-rolled FFI against moving SDKs, the async completion
bridging is the most code of any option, and compile/link iteration on
cgo-style FFI is slow. Rust would be a defensible greenfield choice on a
machine that already had the toolchain; here it is pure setup cost for
no capability gain over Swift.

**Node (considered, rejected without a full row):** runtime present
(v22.18.0) and MCP-First (the JS ecosystem is where many MCP servers
live), but every required capability — AX, CGEvent, ScreenCaptureKit —
is a native macOS API needing a native addon written in Swift/ObjC/C++.
Node would add a layer and keep all the native work. Useful only if the
parent wants the *host* in JS; the *server* should still be native.

## 4. Consequences of choosing Swift (accepted costs)

1. **Ad-hoc signing churn until Developer ID exists** (0 identities
   today): each rebuild loses TCC grants. Mitigations in
   `DESIGN_COREUSE.md` §2.1/§12.3 (`check_permissions` tool, stable
   identifier, documented re-grant). This cost is *shared* by Go/Rust
   binaries and *worse* for Python, so it doesn't change the ranking.
2. **Swift 6 strict concurrency vs C APIs:** `AXUIElementRef` isn't
   `Sendable`; budgeted-for `@preconcurrency` confinement wrappers
   (design §4). One-time friction, contained in `AXClient.swift`.
3. **macOS-26 SDK churn is Apple's to manage, ours to track:** pin code
   to the macOS 14.0 API surface (design §8), re-check headers per Xcode
   bump. Still cheaper than tracking PyObjC/crate lag.
4. **Deployment target 14.0** (floor = `SCScreenshotManager`): excludes
   macOS ≤13, acceptable — this host is on 26 and the incumbent munim
   ships runtime-14.0 binaries too.

## 5. Verification log (reproducible)

```sh
swift --version            # Apple Swift 6.4.2, arm64-apple-macosx26.0
xcode-select -p            # /Applications/Xcode.app/Contents/Developer
xcrun --show-sdk-version   # 27.2
sw_vers                    # macOS 26.6.2 (25G83)
go version                 # command not found
rustc --version            # command not found
python3 --version          # Python 3.9.6 (Xcode framework)
python3 -c "import objc"   # ModuleNotFoundError
file ~/.local/bin/munim-computer-use
  # Mach-O universal (x86_64, arm64), 2.8 MB
codesign -dvv ~/.local/bin/munim-computer-use
  # Developer ID Application: Sheehan Munim (6T5J6U2UVT), runtime 14.0
security find-identity -v -p codesigning   # 0 valid identities
swiftc -o probe probe.swift -framework ApplicationServices \
  -framework ScreenCaptureKit -framework AppKit && ./probe
  # AXIsProcessTrusted()=true; 8 regular apps; AX walk of Terminal:
  # 2 windows, AXButton children advertising AXPress; CGEvent unicode OK
```

Probe sources were written under `/tmp/coreuse-probe/` during this
session only; nothing outside the assigned
`coreuse-research/macos/` deliverables was modified.
