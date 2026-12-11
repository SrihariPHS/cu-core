#!/bin/zsh
cd /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/h2h-20261212
for i in 1 2 3; do
 for t in ad cu; do
  if ps -axo command | grep -E "bench_|verify\.py|[Cc]oreuse|agent-desktop mcp" | grep -v grep | grep -v "h2h-20261212" >/dev/null; then echo "$(date -u +%T) GUARD busy before run$i-$t" >> h2h.log; exit 3; fi
  d=/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/h2h-20261212/run$i-$t; mkdir -p $d
  if [ $t = ad ]; then sed "s#^RESULTS_PATH = .*#RESULTS_PATH = \"$d/agentdesktop-results.json\"#" /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/independent-review2/bench_ad_review.py > $d/bench.py
  else sed "s#^OUT_DIR = .*#OUT_DIR = Path(\"$d\")#" /Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/independent-review2/bench_coreuse_review.py > $d/bench.py; fi
  echo "$(date -u +%T) start run$i-$t load $(sysctl -n vm.loadavg)" >> h2h.log
  perl -e "alarm shift; exec @ARGV" 900 python3 $d/bench.py > $d/run.log 2>&1; echo "$(date -u +%T) end run$i-$t exit=$? load $(sysctl -n vm.loadavg)" >> h2h.log
  sleep 20
 done
done
echo DONE >> h2h.log
