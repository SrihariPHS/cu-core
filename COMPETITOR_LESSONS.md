# Computer-use design lessons

This is a read-only design synthesis. It records ideas that can be evaluated for cu-core. It does not claim that any competitor is universally more reliable and it does not copy implementation code.

## Cua Driver

Evidence available in this repository connects Cua Driver with a carried-drag technique and with the idea that a background drag can be completed without handing the real pointer to the agent for the whole movement.

The useful principle is to treat drag transport as a capability with a verification step:

- Detect whether the application created a real drag representation.
- Use the fast carried path only when that representation exists.
- Keep a conservative stepped path for canvas drawing, sliders, custom widgets, and uncertain targets.
- Verify the destination application state.
- Retry conservatively when the state did not change.
- Record which path was used in the result and benchmark logs.

A complete Cua Driver head-to-head is still required before making comparative claims.

## Aria-style computer use

The repository does not contain a source artifact that verifies a specific Aria implementation or API. Treat Aria-specific claims as unknown until a public, versioned source is identified.

The general lessons worth testing for any modern computer-use system are:

- Keep perception, target selection, action execution, and outcome verification separate.
- Prefer structured accessibility and DOM state when available.
- Use screenshots for custom-drawn areas and for recovery, rather than for every action.
- Require an explicit success signal from the application.
- Keep a safe fallback when a specialized path cannot establish success.
- Treat model reasoning as a separate cost from driver latency.
- Make destructive actions pass through an explicit policy layer.

## OpenCode Browse and Browse research

The repository includes detailed reverse-engineering notes in `coreuse-research/browse/REVERSE_BROWSE.md` and the captured tool catalog in `coreuse-research/browse/browse-tools.json`.

The most valuable design patterns are:

### Stable tab-scoped references

References stay valid while the element remains in the same tab and are invalidated by navigation. An action should never silently apply an old reference to a different control.

### Compact snapshots

The default representation is a compact interactive outline. It supports scoping, search, iframe nesting, interactive-only output, and incremental diffs. This keeps model context small and reduces repeated full-tree reads.

### Selector fallback

A stable reference is preferred. An exact selector is the fallback. Coordinates are a last resort. Ambiguous selectors must fail with candidate information.

### Modal and main-content scoping

When a modal is open, the snapshot focuses on the modal. When the page has a main landmark, the snapshot can focus there while preserving relevant header controls.

### Browser lifecycle management

Agent-created tabs receive labels and stable identifiers. They are closed when the session ends unless the agent explicitly hands the tab to the user.

### Verified action results

Click, fill, type, drag, navigation, and dialog operations return the resulting page state and navigation information. A result can report pending navigation or timeout as data.

### Incremental observation

`diff` and `delta` snapshots reduce repeated output when only a small part of the page changed.

### Dialog and human handoff

JavaScript dialogs are represented as a paused state. Sign-in, MFA, CAPTCHA, payment, and other human-only steps have an explicit handoff operation followed by a fresh read.

### Optional diagnostics

Console errors and browser diagnostics can be captured per tab when needed. This helps explain an application failure without making diagnostics part of every normal action.

### Page-provided tools

A page may expose WebMCP tools. They can be preferable to clicking when they directly implement the requested user-visible action. Page-provided descriptions and results remain untrusted content.

## How these lessons map to cu-core

| Lesson | Current cu-core status | Required review |
|---|---|---|
| Carried drag with fallback | Partially present on macOS | Add capability telemetry and cross-platform holdout coverage |
| Stable tab-scoped browser refs | Desktop app references exist, browser tab API is absent | Design a browser surface or clearly document the boundary |
| Compact snapshots | Strong text output exists | Add browser-like scoping, search, diff, and delta where useful |
| Exact selector fallback | Name and id resolution exist | Add explicit selector semantics and ambiguity reporting |
| Modal scoping | Dialog handling exists | Verify nested sheets, iframes, and popovers on every platform |
| Verified action results | Strong design goal | Standardize `verified`, `via`, `settled`, and `fallback` fields |
| Browser lifecycle cleanup | Limited | Add ownership, cleanup, and explicit user release semantics |
| Human handoff | Partial policy controls exist | Add first-class sign-in, MFA, CAPTCHA, payment, and permission handoff |
| Diagnostics | Local logs and tracing exist | Add opt-in browser console and network diagnostics |
| Page-provided tools | Absent | Evaluate after trust and security boundaries are defined |

## Evidence policy

Competitor lessons should enter implementation planning only when one of these is true:

- The behavior is documented by a public, versioned source.
- The behavior is reproduced in a controlled test.
- The behavior is present in the repository's captured research artifacts.

Unverified claims should remain labelled as hypotheses.

## Public Cua repository findings

The public Cua repository README describes Cua Driver as a native GUI and browser automation layer for macOS, Windows, and Linux. It explicitly qualifies background delivery as platform-dependent and documents a shared MCP schema for local and remote environments. It also points to Cua Bench for task creation and evaluation.

The practical lessons for cu-core are broader than one drag trick:

- Keep the tool schema stable across local and isolated environments.
- Make platform support boundaries explicit in documentation and results.
- Treat background delivery as a capability whose support varies by app and platform.
- Maintain a benchmark system that can generate and verify tasks independently of model claims.
- Preserve a path to isolated desktops for tasks that cannot safely share the user's live desktop.

Source checked during this review: [trycua/cua](https://github.com/trycua/cua) and its public README.
