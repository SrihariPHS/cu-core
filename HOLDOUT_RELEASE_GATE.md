# cu-core Holdout Release Gate

This is a documentation-only release protocol. It is intended to prevent cherry-picked performance claims and to establish a defensible final-product gate for macOS, Linux, and Windows.

## Rules

1. Freeze the workload before implementation changes begin.
2. Keep development seeds separate from holdout seeds.
3. Run baseline and candidate on the same host, app version, account state, and permissions.
4. Randomize baseline and candidate order.
5. Separate cold-start, warm-start, and recovery measurements.
6. Record every attempt, including refusals and failures.
7. Judge success from application-side state, persisted files, browser state, or an independent oracle.
8. Publish the complete case list and all exclusions.
9. Separate tool latency from model reasoning time.
10. Do not optimize the holdout after seeing candidate results.

## Workload dimensions

### Operating systems

- macOS versions supported by the package, including the current release and the oldest supported release.
- Intel macOS and Apple Silicon macOS are both required compatibility targets.
- Linux X11 under more than one window manager.
- Linux Wayland with native Wayland applications.
- Linux XWayland applications.
- Windows 11 x64, which is the intended Windows release target.
- Windows Server or RDP sessions if those environments are supported.

### Application families

- AppKit.
- SwiftUI.
- Finder.
- TextEdit or an equivalent document editor.
- Save and Open panels.
- Chromium.
- Firefox.
- WebKit.
- Electron.
- GTK 3.
- GTK 4.
- WPF.
- Windows Forms.
- WinUI.
- Notepad.
- Calculator.
- File Explorer.
- Applications with custom canvas controls.
- Applications with nested dialogs and sheets.
- Applications with virtualized rows.
- Applications with custom accessibility providers.

### Action families

- Read a compact state.
- Search for a target in a large tree.
- Click.
- Double-click.
- Right-click and context menus.
- Hover and hover-revealed controls.
- Type into ordinary, multiline, password, contenteditable, and redraw-heavy fields.
- Set values in text, checkbox, radio, switch, dropdown, slider, date, and numeric controls.
- Keyboard shortcuts and key sequences.
- Drag rows, files, links, images, cards, canvas objects, and sliders.
- Scroll to and select virtualized rows.
- Open, close, and switch windows.
- Wait for appearance, disappearance, navigation, and value changes.
- Recover after a target is replaced or an application quits.
- Run several independent agents at once.

## Adversarial conditions

Every important action family needs cases with:

- Very large tables and account histories.
- Deep accessibility trees.
- Virtualized content.
- Slow accessibility responses.
- App redraw after every keystroke.
- App redraw after every pointer move.
- Delayed dialogs.
- App launch races.
- App freeze and recovery.
- Application crash or quit during a batch.
- Browser navigation during an action.
- Dynamic dropdown options.
- Duplicate labels and duplicate initial letters.
- Shifted windows and changing window geometry.
- Multiple monitors and mixed display scale.
- Spaces and Stage Manager on macOS.
- User typing while an agent acts.
- User clicking the target app intentionally.
- Another application stealing focus.
- CPU pressure.
- Memory pressure.
- Slow network.
- Packet loss.
- Dropped connection.
- Reconnection.
- Permission denial.
- Secure input.
- Screen capture failure.
- Missing accessibility metadata.
- Old hardware.
- Old browser versions within the support envelope.

## Metrics

For every case record:

- Correct application-side outcome.
- Silent wrong outcome.
- Explicit refusal.
- Timeout.
- Crash.
- Partial action.
- Duplicate action.
- User-focus loss.
- User-input loss.
- Recovery outcome.
- Cold-start latency.
- Warm-start latency.
- Median latency.
- Tail latency.
- Worst latency.
- CPU usage.
- Memory usage.
- Tool calls.
- Model tokens.
- Retries.
- Binary hash.
- OS and application versions.
- Machine load.
- Permission state.
- Seed and case identifier.

## Safety gates

A candidate must satisfy these gates before performance ranking:

- No silent wrong action in critical workflows.
- No unreported user-input loss.
- No unreported foreground theft.
- No false success after an unverified mutation.
- No stale reference that silently targets a different element.
- No destructive action after an ambiguous match.
- No unbounded hang after an application stalls.
- No permission failure that is reported as an application failure.
- No fallback that changes the target application without reporting it.
- No data leak through screenshots, snapshots, logs, or error messages.

The exact rate targets for noncritical failures should be derived from the baseline and product risk. Safety invariants should remain absolute.

## Performance ranking

After safety gates pass, rank candidates by:

1. Broad workload success rate.
2. Silent-error rate.
3. Tail latency.
4. Median latency.
5. Recovery time.
6. CPU and memory cost.
7. Model calls and output size.

A narrow microbenchmark cannot override a broad safety regression.

## Agent usability gate

Run each frozen task with at least two model profiles. Keep the model prompt, tool schema, context budget, and temperature fixed within each comparison.

Report separately:

- Tool-only timing.
- Model reasoning time.
- Total task time.
- Calls per task.
- Tokens per task.
- Recovery turns.
- Model-reported confidence.
- Application-side correctness.

A stronger model can hide a tool problem by retrying. A smaller model can expose an unclear tool contract. Both results are useful and must remain separate.

## Browser-specific gate

Browser tasks require:

- Stable tab identifiers.
- Stable references tied to a tab generation.
- Background-tab creation without disturbing the user.
- Snapshot scoping to dialogs, main content, and iframes.
- Compact snapshots and incremental diffs.
- Exact selector fallback.
- Covered and disabled checks.
- Verified fills and clicks.
- Navigation and redirect reporting.
- Dialog handling.
- User handoff for sign-in, MFA, CAPTCHA, and payment.
- Cleanup of agent-created tabs.

Desktop accessibility control can remain a fallback, but it should expose when the browser-specific path is unavailable.

## Cross-platform gate

The same semantic task should be attempted on each supported platform. The platform adapter may use different mechanics, but the result contract must remain consistent.

Each adapter must report:

- Target application and process.
- Input isolation mode.
- Focus state before and after.
- Permission state.
- Fallback path used.
- Verification method.
- Recovery action.

Unsupported environments should produce a clear support-boundary message. They should not appear as ordinary application failures.

## Evidence package

Every release candidate should publish:

- Frozen case list.
- Development case list.
- Seed list and generator version.
- Baseline commit and binary hash.
- Candidate commit and binary hash.
- Machine and OS details.
- Application versions.
- Permission state.
- Raw logs.
- Application-side outcome logs.
- Aggregated metrics.
- Failure classification.
- Exclusions and reasons.
- Screenshots or recordings for representative cases.
- A risk register.
- A rollback procedure.

## Release decision

The final product can be called production-ready only when the evidence package shows broad correctness, safe failure, reproducible recovery, and acceptable latency across the entire supported matrix.

If a platform or application family has not been tested, describe it as unverified. If a specialized fast path has no conservative fallback, keep it disabled by default until it passes the same gate as the general path.

## Additional harness requirements from independent review

Before sealing the holdout:

- Fix any generator expectation that disagrees with the fixture's actual behavior.
- Give every browser run a unique run token and reject delayed events from older runs.
- Verify all earlier side effects when a batch fails.
- Replace fixed oracle sleeps with condition-based waits and a recorded settle deadline.
- Keep safety-policy tasks in the holdout, including `stop_before`, `allow`, coordinate actions, menu paths, keyboard shortcuts, drags, and repeated presses.
- Measure front exposure with event tracing or high-resolution instrumentation rather than periodic sampling alone.
- Decide whether `tests/fuzz_en.py` is a release test. If it is, document it and include it in CI. If it is exploratory, exclude it from headline evidence.

## Statistical reporting

For zero-event safety metrics, publish an upper confidence bound rather than treating zero observations as proof of zero probability. The bound must include every attempted critical action in the denominator.

Use separate denominators for task success, action success, silent wrong actions, false success, user-input loss, refusals, and retries. Never let a fast failure improve a wall-time comparison without also reporting the failed outcome.

## Cross-platform audit additions

### Linux

Add native Wayland, XWayland, multiple X11 window managers, AT-SPI restart, D-Bus disconnect, hung calls, OCR failure, process cleanup, renderer restart, and large-tree tests. Return an explicit capability result when native Wayland can expose semantics but cannot safely provide input or screenshots.

### Windows

Pin a Windows 11 x64 image, then add elevated targets, UAC and secure desktop boundaries, RDP, locked sessions, WinUI 3, modern .NET, Chrome, Firefox, UIA provider hangs, process-exit verification, cursor races, and user-input contention. A UIA timeout must be independently shown to produce a structured uncertain result rather than a false successful press.

## Scope adjustment

The release gate targets Windows 11 x64 and excludes Windows 10. Intel macOS and Apple Silicon macOS are both required compatibility targets. Generic ARM coverage outside macOS is excluded from this release gate.
