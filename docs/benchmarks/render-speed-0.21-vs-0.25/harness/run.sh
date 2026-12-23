#!/usr/bin/env bash
# run.sh <ver: 021|025> <tree: docx|pdf> <label> [extra pdf args...]
set -euo pipefail
B="${RENDER_BENCH_DIR:?set RENDER_BENCH_DIR to the absolute path of the benchmark scratch folder}"
VER="$1"; TREE="$2"; LABEL="$3"; shift 3
WT="$B/wt-$VER"; ROOM="$B/room-$VER"; PY="$WT/.venv-bench/bin/python"
RES="$B/results"; mkdir -p "$RES"
export PUPPETEER_EXECUTABLE_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
cd "$ROOM"
rm -rf "data-room-$TREE"
TAG="$VER-$TREE-$LABEL"
if [[ "$TREE" == docx ]]; then
  if [[ "$VER" == 021 ]]; then
    CMD=("$PY" -c "from pathlib import Path; from synthvdr.render.docx import render_tree_docx; print(render_tree_docx(Path('data-room'), Path('data-room-docx')))")
  else
    CMD=("$PY" -m synthvdr render-docx --room .)
  fi
else
  CMD=(node "$WT/synthvdr/render/pdf.mjs" --src data-room --out data-room-pdf --scan-profile none "$@")
fi
printf '%q ' "${CMD[@]}" > "$RES/$TAG.cmd"; echo >> "$RES/$TAG.cmd"
/usr/bin/time -l "${CMD[@]}" > "$RES/$TAG.out" 2> "$RES/$TAG.time" &
TPID=$!
python3 "$B/harness/sampler.py" "$TPID" > "$RES/$TAG.sample" &
SPID=$!
wait "$TPID"; RC=$?
wait "$SPID" || true
echo "rc=$RC" >> "$RES/$TAG.out"
N=$(find "data-room-$TREE" -type f | wc -l | tr -d ' ')
BYTES=$(find "data-room-$TREE" -type f -print0 | xargs -0 stat -f %z | awk '{s+=$1} END {print s}')
echo "files=$N bytes=$BYTES" > "$RES/$TAG.size"
(cd "data-room-$TREE" && find . -type f | sort | xargs shasum -a 256) > "$RES/$TAG.sha"
