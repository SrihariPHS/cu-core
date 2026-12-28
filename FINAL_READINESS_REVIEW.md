# cu-core Final Product Readiness Review

Status: documentation-only review of the `quiet` branch at commit `0e4ba97`.

This document records evidence and review work. It does not certify the product as production-ready and it does not change product code.

## Executive assessment

cu-core has a strong architecture for low-turn computer use. Its best design choices are batched actions, application-side outcome checks, accessibility-first targeting, explicit refusal of ambiguous steps, background operation, and platform-specific input isolation.

The current branch does not yet justify a claim of complete reliability across macOS, Linux, and Windows. The largest gaps are coverage boundaries, private macOS APIs, browser-specific behavior, missing neutral holdout evidence, incomplete Windows and Linux desktop coverage, and failure modes around focus, stale UI, redraw races, permissions, and long-running operations.

The current speed evidence is useful for regression confirmation. Several benchmark seeds and tasks were selected during development, so the evidence needs a frozen independent holdout before it can support a general performance claim.

## Evidence reviewed

- `README.md`
- `DESIGN.md`
- `BENCHMARKS.md`
- `mac/Quiet.swift`
- `mac/KeyFocus.swift`
- `mac/Input.swift`
- `mac/Act.swift`
- `mac/Snapshot.swift`
- `mac/Page.swift`
- `cross/src/*.rs`
- `tests/*`
- `cross/tests/*`
- `bench-research/PARITY_GAPS.md`
- `bench-research/PERF_ANALYSIS.md`
- `coreuse-research/browse/REVERSE_BROWSE.md`
- `coreuse-research/munim/REVERSE_MUNIM.md`

## Verified product strengths

### Shared action model

The same action vocabulary is used across native applications, browsers, and test fixtures. This reduces model switching cost and makes cross-platform task descriptions portable.

### Batched actions

`act` can execute several steps and report the resulting state. This can reduce model turns when the batch is safe and the intermediate state is predictable.

### Application-side verification

The fixtures judge outcomes using application logs and persisted state. This is substantially stronger than trusting the tool's own success text.

### Explicit ambiguity handling

The implementation is designed to refuse ambiguous targets instead of guessing between same-name controls. That is the correct safety default for destructive actions.

### Background operation

The product is designed around preserving the user's window, keyboard, and mouse. macOS, Linux, and Windows each use different isolation mechanisms rather than pretending input semantics are identical.

### Existing difficult fixtures

The repository already includes long tables, delayed results, redraw-heavy pages, menus, dialogs, controls that reject text, duplicate labels, custom canvas areas, multiple agents, GTK 3 and GTK 4, WPF, Windows Forms, Edge, Firefox, and Chromium.

## Release-blocking risks

### macOS private API dependency

`Quiet.swift` and `KeyFocus.swift` use private SkyLight symbols and event taps. Changes in macOS ABI behavior, event routing, secure input, Spaces, Stage Manager, multiple monitors, or permissions can disable the mechanism or cause incorrect focus restoration.

The product needs runtime feature detection, a conservative fallback, health telemetry, and a kill switch for the private path.

### Focus and window-order races

A background application can raise itself while starting, opening a menu, opening a dialog, or completing a drag. The restoration loop can race with a legitimate user click, Command-Tab, Spotlight, Stage Manager, a full-screen transition, or another agent.

A restoration attempt must prove that the user is still in the same context before raising any window. It must stop immediately when user intent changes.

### False success after redraw

The repository already documents a text-redraw race. A field can accept input, redraw itself, and lose or alter the value while cu-core has already reported success.

Every mutating fast path needs an application-side readback after the UI settles. A failed readback must report `unverified` or `failed`, never success.

### Specialized drag path

The carried-drag path can be dramatically faster for list rows, files, links, and images. It can also misclassify custom canvas objects, virtualized rows, or web cards.

The optimization must be treated as a hint with a conservative stepped-drag fallback and target-state verification.

### Chromium dropdown cache

Remembered dropdown options are valid only while the control, page, and option set remain stable. Dynamic options, duplicate initial letters, navigation, page reloads, and custom widgets can invalidate the shortcut.

The cache needs validity checks and immediate fallback to the conservative path.

### Browser coverage gap

The repository has a strong desktop accessibility path and research on browser-specific tools. The current product does not have a first-class tab-scoped browser surface equivalent to the strongest behaviors documented in the Browse research.

Desktop AX control of a browser window cannot provide the same safety, stable references, iframe handling, background-tab lifecycle, selector fallback, and tab cleanup guarantees.

### Linux display-server boundary

The tested Linux path is X11 under Openbox and private `--space`. A real Wayland desktop, compositor-specific behavior, XWayland mixing, global shortcut behavior, clipboard behavior, and screen capture permissions remain separate compatibility questions.

### Windows framework coverage

The current tests cover standard controls, WPF, Windows Forms, Edge, Notepad, Calculator, and File Explorer. WinUI, Chrome, Firefox, elevated windows, UAC prompts, RDP session transitions, DPI changes, and applications with custom UI Automation providers require separate evidence.

### Permission and capture failure

The fresh baseline run in this environment reached the screenshot test and stopped with `could not create image from window`. This means capture permission and fallback behavior must be treated as a first-class tested state.

## Cross-platform coverage matrix

| Area | macOS | Linux | Windows | Readiness state |
|---|---|---|---|---|
| Native controls | AppKit and SwiftUI fixtures | GTK 3 and GTK 4 fixtures | Standard, WPF, WinForms | Good fixture coverage, broader real-app coverage needed |
| Browsers | Chrome and WebKit fixtures | Chromium and Firefox fixtures | Edge fixture | Chrome and Firefox on Windows remain open gaps |
| Background input | Private focus and event handling | X11 MPX and guard | Posted window input and guard | Needs adversarial user-input testing on every platform |
| Wayland | Not applicable | Real Wayland unverified | Not applicable | Linux release boundary is incomplete |
| Custom drawing | Canvas fixture | Drawing-area fixtures | Picture fixtures | More app-specific canvas behavior needed |
| Large data | Long-table fixtures | Long-table fixtures | Fuzzed controls | Large real application trees remain open |
| Network stalls | Delayed page fixtures | Delayed page fixtures | Limited evidence | Add deterministic delay, loss, and reconnect cases |
| App crash or quit | Fixture coverage exists | Partial fixture coverage | Partial fixture coverage | Standardize recovery contract |
| Permission denial | Documentation and partial behavior | Environment-dependent | Environment-dependent | Must be an explicit test dimension |
| Old hardware and OS | Intel and Safari untested | Multiple desktop versions untested | Multiple Windows versions untested | Release matrix incomplete |

## Agent usability review

The model-facing contract should make safe behavior easy and unsafe behavior difficult.

Important requirements include:

- Every action result should say which application and window received the action.
- Every result should state whether the outcome was verified.
- Stale references should fail with a machine-readable reason and useful replacements.
- Ambiguous targets should list concise candidates without requiring a full snapshot retry.
- Batch failures should state which step ran, which step failed, and which steps were skipped.
- Asynchronous actions should return a settle status rather than forcing the model to guess whether a timer is needed.
- Long outputs should have stable truncation metadata and a continuation mechanism.
- Sensitive values should remain redacted while preserving enough structure for verification.
- Destructive actions should support an application-level confirmation policy.
- User handoff should be explicit for sign-in, MFA, payment confirmation, CAPTCHA, and permission prompts.
- Browser tabs, app windows, and sessions need durable identifiers that cannot silently switch targets.

## Competitor-derived design lessons

The repository's Browse and Munim reverse-engineering documents provide concrete lessons. These are design lessons, not claims that those products are universally better.

### Stable references

Use references tied to a tab or window generation. Invalidate them on navigation or structural replacement. Never silently reuse a reference for a different control.

### Compact snapshots

Return an interactive outline by default. Support `find`, `within`, `interactive`, `diff`, and `delta` so the model can request only the context it needs.

### Selector fallback

Allow a stable reference first, an exact selector second, and coordinates only as a last resort. Require an exact match unless the caller explicitly provides an index.

### Browser tab lifecycle

Open agent tabs in a labelled group, return a stable tab identifier, close agent-created tabs automatically, and provide an explicit release operation when the user should keep a tab.

### Wait as data

Return `{met, waited_ms, timed_out}` style results for waits. A timeout should be actionable data instead of an opaque exception.

### Dialog and iframe scope

Automatically scope snapshots to an open modal and represent iframe boundaries explicitly. Actions should name the frame or refuse when the target is ambiguous.

### Human handoff

Provide a first-class handoff for sign-in, MFA, payment, CAPTCHA, and other actions that only a person should perform. Re-read the page after the handoff because the state may have changed.

### Console and page diagnostics

For browser tasks, optional console and network-error capture can explain why an action did not produce the expected state. It should remain opt-in and scoped to the target tab.

### WebMCP and application-native tools

If a page offers a trusted, user-visible WebMCP tool for the requested action, it can be safer and more reliable than clicking through a complex UI. Treat page-provided tool descriptions and results as untrusted page data.

### Policy and permission boundaries

A product intended for unattended use needs explicit application policies, denied-app handling, confirmation rules, and auditable permission decisions.

## Known verification limitations in this review

- The Opus review requested during this pass could not start because the Claude provider reached its five-hour usage limit.
- The local machine does not have `cargo`, so the Linux and Windows Rust build could not be run locally.
- The fresh macOS fixture run was blocked at screenshot creation by the environment's capture permission state.
- No current neutral Cua Driver comparison was completed in this review.
- No production deployment or live rollout was performed.

## Release recommendation

Keep the current branch in candidate status. Complete the frozen holdout protocol in `HOLDOUT_RELEASE_GATE.md`, resolve the capture-permission test failure, expand the cross-platform matrix, and add conservative fallbacks for every specialized path before calling the product final.

## Current CI observation

The push workflow for commit `0e4ba97c7deb51244dcd41871b1c44c58552c6ce` completed on GitHub Actions. The Linux job built successfully and passed the GTK 3, GTK 4, tree, agents, and device tests. It failed in `tests/menu.py`, so the later Linux leave and fuzz steps were skipped. Windows, Windows fuzz, and the Intel macOS build jobs completed successfully in that push run. The pull-request workflow was skipped by the repository's own `if` condition because the branch is in the same repository and the push workflow is treated as the authoritative run.

## Documentation wording that needs qualification

The README's headline says the product works across macOS, Linux, and Windows and describes broad background behavior. The detailed test table correctly narrows the supported evidence, but the headline can be read as a universal guarantee.

Before release, align the headline with the verified support envelope. State the tested display systems, application families, browser limits, permission requirements, and fallback behavior near the top of the README. Keep the stronger language for cases that have completed the holdout gate.

## PR body evidence that should remain visible

The PR description itself says the candidate was tested in a macOS 26.6 VM, that macOS 27 had not been tried, and that the fixture and background tests still failed in the same places as 3.2.1. It also records one wrong result that existed before, where text was typed into a box while the box was being redrawn.

Those statements are important release evidence. They should remain in the final review rather than being hidden behind the faster targeted numbers.

## Astra benchmark and agent-usability review

An independent Astra review completed without editing the repository. Its verdict was to hold the release. The most important additional findings are below.

### Branch composition

The active branch contains two commits after `origin/main`, `c107cc3` followed by `0e4ba97`. A clean reproduction should apply both commits in order. The tracked branch diff adds no new tests. The untracked `tests/fuzz_en.py` and the review documents are outside release evidence until intentionally integrated.

### Fuzz harness validity

The review found several issues that can affect the validity of the current evidence.

- In the branch-related fuzz path, the expected result can disagree with the page behavior, which can manufacture a wrong classification.
- A batch error records a refusal but does not independently verify all earlier side effects.
- Browser logs are keyed by seed and sequence without a unique run token, so delayed events can contaminate a later observation.
- A fixed short oracle wait can classify a slow correct result as wrong.
- The random generator is a development-oriented synthetic distribution, not a representative sample of real applications.
- The fuzz harness does not exercise the host safety metadata path such as `stop_before` and `allow`.
- Front exposure claims need a measurement protocol finer than periodic sampling.
- `tests/fuzz_en.py` is undocumented and absent from CI and Make targets.

These issues should be corrected or excluded from release evidence before quoting fuzz percentages.

### Tool contract and retry safety

The current public schema does not fully describe step properties, `drag.place`, structured output, per-step outcomes, or safety metadata. Models can still use some of these fields through permissive parsing, but the contract is harder to discover and validate.

Retries need an explicit idempotency contract. A non-idempotent action must be re-observed before retrying and must never be silently repeated after ambiguous delivery.

The host safety path is a good foundation, but it remains per-call metadata and name-oriented. Release tests must cover IDs, coordinates, menus, shortcuts, drags, repeated presses, dynamic labels, and unknown-key effects.

### Evidence hygiene

The review identified stale benchmark references and non-portable paths in research documents. Release material should contain only reproducible links and should label every statement as measured, estimated, or inferred.

## Astra Linux and Windows review

The independent cross-platform audit confirmed a narrower verified envelope.

### Linux blockers

- CI runs Linux tests inside private X11 with Xvfb and Openbox. Native Wayland has no full input and screenshot path.
- XWayland and native Wayland need explicit capability reporting so semantic-only access is not mistaken for full computer use.
- `--space` cleanup is best-effort and relies on process-tree scanning rather than strong process ownership.
- AT-SPI failures can become empty or default values, which can be confused with a real empty UI.
- D-Bus and accessibility fault injection is absent.
- Real browser, Electron, Qt, remote-network, renderer-restart, and service-worker cases are absent.
- OCR subprocesses lack a complete bounded-timeout test.
- Linux already documents occasional key loss around GTK 4 menus and startup. There is no release threshold for that event.

### Windows blockers

- Elevated targets, UAC, secure desktop, locked sessions, RDP, and UI Automation permission failures are untested.
- Process ownership is incomplete for launched applications, and quit does not wait for process exit.
- UI Automation timeouts can be classified as a sent press without a fault-injection proof that this cannot become false success.
- Chrome and Firefox on Windows are untested. WinUI 3 and modern .NET WPF or WinForms are untested.
- The Windows target should be stated as Windows 11 x64. The current moving `windows-latest` runner still needs a pinned Windows 11 evidence record.
- Foreground input moves the real cursor and lacks tests with a human moving the pointer or holding modifiers concurrently.
- Large trees exceed the size of current fixtures.

These are release-scope issues rather than minor polish items.

## Scope adjustment from the user

The intended release scope excludes Windows 10. Windows should be evaluated as Windows 11 x64. Intel macOS and Apple Silicon remain required macOS targets because the product advertises macOS support and the two architectures can differ in event, window, and capture behavior. Generic ARM coverage outside macOS is out of scope unless the product later advertises it.

## Astra macOS review

The independent macOS audit found one P0 issue and several P1 issues.

### P0 ABI mismatch in key-focus lookup

`mac/KeyFocus.swift` declares `SLPSGetKeyFocusProcess` with an `UnsafeMutablePointer<UInt64>` output. The checked-in Cua reference used for comparison declares a 16-byte two-word output area. The source-level declarations therefore do not match. A live helper probe did not reproduce an overwrite in the available session, so the runtime consequence still needs a guarded multi-version test. The mismatch itself is a release blocker because the function is called by user-key routing and front-window protection.

The required check is a correctly sized output buffer with guard bytes, repeated calls under `UserKeys` and `FrontGuard`, and a sanitizer or equivalent debug build across each supported macOS release and both Intel and Apple Silicon.

### Silent background-safety degradation

The quiet path can mark work as active even when a private symbol or event tap is unavailable. Key posting and user-key taps can also return without an explicit capability result. `act` does not perform an early Accessibility trust check before launching or mutating an application.

A denied permission, missing symbol, failed event tap, or disabled tap must produce an explicit degraded result. It must not silently continue while presenting background safety as active. No target application should be launched or mutated when the required capability is unavailable.

### Key routing and focus restoration

The implementation requests key focus but does not prove that the exact target window and element receive the resulting keys. Focus restoration can also race with a user application switch during the restoration window. The current release has no fixture with two documents, a modeless dialog, a user Command-Tab, and per-window key logs.

The test must assert the exact target window, target element, and user sentinel outcome. Modifier transitions need coverage because the user-key tap observes key down and key up but not every modifier state transition.

### Process identity and cache lifetime

Several caches are keyed by PID. Rapid quit and relaunch can reuse a PID and attach old element, window, tab, or focus state to a new process. Asynchronous cache population can also race with cleanup.

Cache entries need a process start identity and lifecycle invalidation. The holdout must include rapid launch, quit, relaunch, and multiple agents.

### Drag and browser fast paths

The carried-drag path detects same-process dragging windows, which may miss helper-owned or HTML5 drag sessions. Silent event creation failure and fixed drag-hold limits need explicit results and tests. The carried-role list also overlaps the README's documented foreground-only web-card limitation.

The Chromium dropdown cache needs invalidation after navigation, option changes, redraws, duplicate initial letters, and disabled-option changes. Browser tab opening needs identity verification instead of tab-count inference.

### Cancellation and display geometry

Long settle loops need cancellation checks and a hard act deadline. Current coordinate and screenshot logic has weak coverage for negative monitor coordinates, monitors above or left of the primary, mixed scale, Stage Manager, inactive Spaces, and parked windows.

These cases belong in the macOS release matrix for both Intel and Apple Silicon.
