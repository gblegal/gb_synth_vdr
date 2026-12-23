#!/usr/bin/env bash
set -uo pipefail
B="${RENDER_BENCH_DIR:?set RENDER_BENCH_DIR to the absolute path of the benchmark scratch folder}"; R="$B/harness/run.sh"
while pgrep -f "wt-021/synthvdr/render/pdf.mjs" >/dev/null; do sleep 5; done
log(){ echo "$(date +%T) $* load=$(sysctl -n vm.loadavg)" >> "$B/results/sequence.log"; }
log start; "$R" 025 pdf j1-warm --jobs 1; log done 025 pdf j1-warm
for i in 1 2 3; do
  for spec in "021 pdf r$i" "025 pdf r$i" "025 pdf j1-r$i --jobs 1" "021 docx r$i" "025 docx r$i"; do
    log begin $spec; "$R" $spec; log end $spec
  done
done
log finished
