#!/bin/zsh
# Continuous reinforcement loop for cu-core: re-runs the benchmark matrix,
# appends results to a history log, and tracks the best median per level.
# Usage: bench-loop.sh [iterations]   (0 or omitted = run forever)
HIST="$HOME/.cu/bench-history.log"
ITER=0
MAX=${1:-0}
mkdir -p "$HOME/.cu"
touch "$HIST"
while true; do
  ITER=$((ITER + 1))
  RESULT=$(python3 - <<'EOF'
import subprocess, time, statistics, json
def bench(cmd, n=5):
    runs = []
    for _ in range(n):
        t0 = time.perf_counter()
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        runs.append(round((time.perf_counter() - t0) * 1000) if p.returncode == 0 else None)
    ok = [r for r in runs if r]
    return round(statistics.median(ok)) if ok else None
out = {
  "safari_js_ms": bench(["cu-cli", "safari.js", "1+1"]),
  "safari_title_ms": bench(["cu-cli", "safari.title"]),
  "ax_state_ms": bench(["cu-cli", "ax.state", "Safari"], 3),
  "ping_ms": bench(["cu-cli", "ping"]),
}
print(json.dumps(out))
EOF
)
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $RESULT" | tee -a "$HIST"
  if [ "$MAX" -gt 0 ] && [ "$ITER" -ge "$MAX" ]; then break; fi
  sleep 2
done
echo "loop done: $ITER iterations"
