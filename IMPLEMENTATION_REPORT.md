# Implementation report

Commit `afee12d541f3d8d2ed138f81e044ad4a125a5ec0`

Branch `quiet`, pushed to the existing pull request branch.

## Files changed

| File | Change |
|---|---|
| `cu.c` | Added opt-in MCP text-only mode, reconnect negotiation, CLI parsing for both flag positions, and an 8 MiB line buffer limit |
| `mac/Browser.swift` | Reworked browser target discovery and CDP transport with timeouts, loopback validation, response limits, event filtering, cancellation, request IDs, and cleanup |
| `mac/BrowserTool.swift` | Added a new batched browser tool with up to 20 steps, navigation, selector or coordinate clicks, typing, scrolling, JavaScript, raw CDP, compact state read-back, and optional expectation checks |
| `mac/Server.swift` | Added the browser tool schema and routing, per-connection text-only negotiation, image suppression only when explicitly requested, and an 8 MiB request limit |
| `mac/Tools.swift` | Allowed the browser batch tool without Accessibility permission and routed it to the implementation |
| `mac/Tests.swift` | Cancellation now fails honestly and reports only executed tests |
| `tests/client.py` | Added text-only initial connection, reconnect, and suffix-flag coverage |
| `tests/browser_transport.py` | Added fake-endpoint tests for target discovery, oversized responses, timeout bounds, and non-loopback WebSocket rejection |
| `tests/fuzz.py` | Refusal-only fuzz runs now count as wrong instead of passing with no completed actions |
| `README.md` | Documented the new browser batch surface and its isolated-profile boundary |
| `BENCHMARKS.md` | Added current verification results and explicit benchmark limitations |

## Behavior added

### MCP transport

- `cu --text-only mcp`
- `cu mcp --text-only`
- Sends a notification before initialization
- Repeats the notification after daemon reconnect
- Keeps default image behavior unchanged
- Refuses the flag for non-MCP commands
- Reports oversized requests instead of growing memory without a bound

### Browser batch tool

- Reuses one local CDP connection for a batch
- Supports up to 20 ordered steps
- Supports `navigate`
- Supports selector and coordinate `click`
- Supports `type` with optional selector and replacement
- Supports directional `scroll`
- Supports bounded `eval`
- Supports bounded raw `cdp`
- Returns target ID, step results, compact page text, URL, title, and controls
- Supports `expect` for a text read-back check
- Reports that state was read, without claiming action verification when no expectation was supplied
- Rejects `profile:"isolated"` because isolated lifecycle management is not implemented

### Browser safety

- Only loopback WebSocket endpoints are accepted
- The DevTools port must be an integer from 1 through 65535
- Target discovery times out after three seconds
- CDP operations time out after fifteen seconds
- Target lists and CDP messages are capped at 1 MiB
- Method names and script, selector, URL, and text sizes are bounded
- CDP errors are surfaced
- WebSocket and URLSession resources are closed on completion or failure

### Reliability fixes

- Windows typing re-resolves and refocuses the target after redraws before inserting text
- This addresses the prior WinForms silent cross-field typing failure
- Cancelled UI test suites no longer report unexecuted tests as passed
- Fuzz suites no longer report a green run when every useful action was refused

## Verification

Local checks passed.

- `make clean all`
- `python3 -m py_compile tests/*.py cross/tests/*.py`
- `python3 tests/client.py`
- `python3 tests/browser_transport.py`
- MCP initialize and tools/list smoke test
- Explicit isolated-profile refusal smoke test
- `git diff --check`

The fresh GitHub run `52233498930` completed successfully.

- Linux passed
- macOS passed
- Windows passed
- Windows fuzz WinForms, WPF, and Edge passed in covered, front, and seed-zero variants

## Honest parity review

The implementation now has a faster browser path and stronger transport safety. It remains a partial Cua parity implementation.

Still missing or incomplete

- Isolated browser profile creation and cleanup
- Persistent named browser sessions
- Runtime browser grants and revocation
- Stable generation-bound browser tokens
- Native Wayland backend
- Full structured per-step effect metadata
- Full browser lifecycle ownership
- A neutral Cua-versus-cu-core benchmark
- Independent holdout tasks with randomized interleaving

Benchmark cautions

- Existing model benchmarks use small samples
- Several seeds were selected during development
- Model reasoning time is mixed into wall time
- Some historical tasks have protocol-level success criteria
- Fixed waits bias end-to-end timing
- Text-only timings cannot be compared fairly with screenshot-enabled runs
- The new Windows matrix passed, but I did not independently recompute every historical fuzz counter from raw logs

The work was committed and pushed. It was not merged directly to `main` or presented as a universal three-times speed or reliability claim.
