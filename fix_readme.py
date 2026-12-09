import pathlib, re
p = pathlib.Path("coreuse/README.md"); s = p.read_text()
def rep(old, new):
    global s
    assert old in s, f"NOT FOUND {old[:80]!r}"
    s = s.replace(old, new, 1)

rep("## Tools (19)", "## Tools (20)")
rep("1.2s snapshot cache", "4s snapshot cache")
rep("`COREUSE_AX_WORKERS` | `6`", "`COREUSE_AX_WORKERS` | `8`")
rep("`Safety.swift` (deny-list/confirm/audit), `Models.swift` (errors/session state).",
    "`Safety.swift` (deny-list/confirm/audit), `Models.swift` (errors/session state),\n`Background.swift` (SkyLight focus-without-raise window-key sessions + purple agent cursor).")
# env rows
rep("| `COREUSE_ALLOW_SECURE_FIELD_INPUT` | unset | `1` allows typing into secure fields (throwaway creds only) |",
    "| `COREUSE_ALLOW_SECURE_FIELD_INPUT` | unset | `1` allows typing into secure fields (throwaway creds only) |\n| `COREUSE_NO_CURSOR` | unset | `1` disables the purple agent-cursor tag |\n| `COREUSE_TIMING` | unset | `1` enables per-segment press timing logs on stderr (diagnostics) |")
# verify-bg path + wording
s = re.sub(r"live in `[^`]*verify-bg20[^`]*` once complete\.",
           "in `../verify-bg2/` (16/20 fully background; the 3 steals found there since fixed — see `../BENCHMARKS.md`).", s, count=1)
# error-code table after Audit log bullet
rep("""## Configuration (env)""",
"""### Error codes agents will hit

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

## Configuration (env)""")
# Replace the stale in-README benchmark section with a pointer to canonical BENCHMARKS.md
start = s.index("## Benchmarks vs munim-computer-use")
m = re.search(r"\n## ", s[start+10:])
end = start + 10 + m.start() + 1
new_bench = """## Benchmarks

Canonical measured comparisons live in [`../BENCHMARKS.md`](../BENCHMARKS.md):
proper warm-protocol three-way test (aside/coreuse/agent-desktop), the
coreuse-vs-agent-desktop re-audit after the speed fixes, micro-benchmarks,
the background audit, methodology/caveats, charts, and filmed runs.
Generated from the committed result JSONs by `../bench/make_benchmarks.py`.
"""
s = s[:start] + new_bench + s[end:]
# fix any remaining stale count in verification text
s = s.replace("tools/list = 19", "tools/list = 20").replace("19 tools", "20 tools")
p.write_text(s); print("readme patched")
