"""Print a run's tool calls and answers: python3 show.py LOG [chars]"""
import json, sys
n = int(sys.argv[2]) if len(sys.argv) > 2 else 700
for l in open(sys.argv[1]):
    if not l.startswith("{"): continue
    e = json.loads(l)
    if e.get("type") in ("assistant", "user") and isinstance(e.get("message", {}).get("content"), list):
        for b in e["message"]["content"]:
            if b.get("type") == "tool_use": print(">>", b["name"].split("__")[-1], json.dumps(b["input"], ensure_ascii=False)[:n])
            if b.get("type") == "tool_result": print("<<", str([c.get("text", "[image]") for c in b["content"]] if isinstance(b["content"], list) else b["content"])[:n])
            if b.get("type") == "text": print("--", b["text"][:n])
    i = e.get("item", {})
    if e.get("type") == "item.completed":
        if i.get("type") == "mcp_tool_call": print(">>", i["tool"], json.dumps(i["arguments"], ensure_ascii=False)[:n]); print("<<", str([c.get("text", "[image]") for c in (i.get("result") or {}).get("content", [])])[:n], i.get("error") or "")
        elif i.get("text"): print("--", i["text"][:n])
