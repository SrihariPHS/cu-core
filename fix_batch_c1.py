import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs, replace_all=False):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new) if replace_all else s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

# shared props + click dedupe first
patch("Tools.swift", [(
"""let matchProp: [String: Any] = ["type": "object", "description": "Resolve the target server-side from a fresh snapshot of the app (from app/pid args or this session's last snapshot): {query?: string — matched case-insensitively against role/title/description/value (optional when role given); role?: string role substring; subrole?: string subrole substring (e.g. CloseButton); index?: int 0-based among ranked matches}. Saves a separate get_app_state before clicking. Ambiguous top-tier matches (no index) fail with MATCH_AMBIGUOUS listing candidates."]""",
"""let matchProp: [String: Any] = ["type": "object", "description": "Resolve the target server-side from a fresh snapshot of the app (from app/pid args or this session's last snapshot): {query?: string — matched case-insensitively against role/title/description/value (optional when role given); role?: string role substring; subrole?: string subrole substring (e.g. CloseButton); index?: int 0-based among ranked matches}. Saves a separate get_app_state before clicking. Ambiguous top-tier matches (no index) fail with MATCH_AMBIGUOUS listing candidates. NOTE: match resolution takes a fresh snapshot and expires any ids you were holding."]"""),
(
"""let returnStateProp = p("boolean", "After acting, append a fresh get_app_state of the affected app under \\"state\\" so you can verify the result (ids from it replace prior ids)")""",
"""let returnStateProp = p("boolean", "After acting, append a fresh get_app_state of the affected app under \\"state\\" so you can verify the result (ids from it replace prior ids)")
let stateQueryProp = p("string", "With return_state: only return elements (plus ancestors) whose role/title/description/value contains this text; retries briefly until matched (result carries state_query_matched)")
let settleProp = p("number", "Settle wait before return_state snapshot in ms (default 80, max 2000)")
let maxElementsProp = p("integer", "Snapshot size cap for return_state/match snapshots (default 800)")
let allowDeniedProp = p("boolean", "Override deny-list for this call (audited)")"""),
# click: drop its bespoke settle_ms + allow_denied_app entries (unified props added below)
(
""", "settle_ms": p("number", "Settle wait before return_state snapshot (default 200, max 2000)")""",
""""""),
])

# replaceAll: return_state tools gain state_query/settle/max_elements; match tools gain app/bundle_id/allow_denied
patch("Tools.swift", [(
'''"return_state": returnStateProp''',
'''"return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp''')], replace_all=True)
patch("Tools.swift", [(
'''"match": matchProp''',
'''"match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp''')], replace_all=True)

# click had its own allow_denied_app entry before session_id — remove the now-duplicate (first occurrence only, in click schema)
p = ROOT/"Tools.swift"; s = p.read_text()
dup = '"allow_denied_app": p("boolean", "Override deny-list"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp'
if dup in s:
    s = s.replace(dup, '"session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp', 1)
    p.write_text(s); print("click dup allow_denied removed")
else:
    print("click dup pattern not found (check manually)")
print("batch C1 done")
