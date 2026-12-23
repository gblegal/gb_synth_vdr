# Render speed: 0.21.0 against 0.25.0

Measured 5 December 2026 on Project Halyard (at `v1.0.0`: 800 documents, 31 listed in
`_key/scanned.csv`), to check the speed-up 0.22.0 promised when it overhauled `pdf.mjs`.

**Result: the PDF tree renders 20.2× faster (954 s → 47 s) and uses 2.6× less CPU. The DOCX tree
is unchanged. Both trees together render 11.6× faster (993 s → 86 s).** The 0.22.0 changes did what
they claimed. One regression came with them: at its default four workers, 0.25.0 corrupted a page
in some scans, so its PDF output was not byte-reproducible. 0.25.2 fixes that (see the
last section).

## Results

Median of three timed runs after one untimed warm-up, range in brackets. Every run is in
[`runs.csv`](runs.csv).

| Version, tree | Workers | Wall (s) | CPU, user+sys (s) | Peak tree RSS (MB) | Files / bytes |
|---|---|---|---|---|---|
| 0.21.0 DOCX | 1 (no option) | 38.7 (36.7–39.1) | 38.2 (36.3–38.6) | 179 | 800 / 31,368,541 |
| 0.25.0 DOCX | 1 (no option) | 38.5 (36.5–38.7) | 38.1 (36.2–38.3) | 182 | 800 / 31,368,541 |
| 0.21.0 PDF | 1 (no option) | **954.0** (953.5–956.4) | 317.2 (314.8–318.0) | 825 | 800 / 81,295,521 |
| 0.25.0 PDF | 4 (default) | **47.2** (46.8–48.0) | 120.4 (115.3–123.0) | 1,534 | 800 / 81.31–81.39 MB, varies |
| 0.25.0 PDF | `--jobs 1` | 87.0 (83.3–93.8) | 119.4 (111.4–124.5) | 1,153 | 800 / 81,295,521 |

## How the ratios are computed

Each ratio divides the 0.21.0 median by the 0.25.0 median.

- **PDF, each version's own command:** 954.0 ÷ 47.2 = **20.2×** on wall time. Pairing the worst
  and best runs instead gives 19.9× (953.5 ÷ 48.0) to 20.4× (956.4 ÷ 46.8). CPU: 317.2 ÷ 120.4 = 2.6×.
- **Where the PDF gain comes from:** at one worker 0.25.0 is still 954.0 ÷ 87.0 = **11.0×** faster.
  That part comes from waiting for `load` instead of `networkidle0`, which imposed a 500 ms
  network-silence wait on every document, and from reusing one page instead of opening one per
  document. The pool of four workers adds 87.0 ÷ 47.2 = 1.84×.
- **DOCX:** 38.7 ÷ 38.5 = 1.00×. `synthvdr/render/docx.py` is identical in both tags.
- **Both trees:** (38.7 + 954.0) ÷ (38.5 + 47.2) = **11.6×**.

## Method

- **Input:** a copy of the frozen room, with `data-room/` and `_key/scanned.csv` hash-checked
  against `v1.0.0`. Both versions read the same frozen `scanned.csv`; `write-scanned` was not run
  or timed.
- **Code:** each tag in its own detached git worktree, with its own uv venv (Python 3.12.2,
  python-docx 1.2.0, lxml 6.2.1, PyYAML 6.0.4, `pip install -e ".[docx]"`). Both used Node 24.16.0
  and puppeteer 25.18.1 from `~/node_modules`.
- **Chrome:** neither tag sets an executable path, and puppeteer 25.18.1's own Chrome 157 was not
  installed. Both therefore ran the installed Google Chrome 158.0.8127.108 via
  `PUPPETEER_EXECUTABLE_PATH`.
- **Machine:** one desktop machine, used for every run, with more than four cores, so the core
  count did not limit the default of four workers. The scratch folder was named `*.noindex`
  so Spotlight stayed out of it.
- **Timing:** `/usr/bin/time -l` gave wall time, user+sys and the largest single process's RSS.
  Its CPU figure includes Chrome's helper processes: a process-tree sampler's lower bound
  (`harness/sampler.py`) sat below it on every run. Peak tree RSS is that sampler's peak sum of
  RSS over node, Chrome and its helpers, polled every 0.25 s.
- **Order:** the versions ran interleaved (`harness/all.sh`, timestamps and load in
  [`sequence.log`](sequence.log)), and each output tree was deleted before its run.
- **Commands,** run from the room copy:

  ```bash
  # 0.21.0 DOCX (the snippet its /vdr-package skill gives)
  python -c "from pathlib import Path; from synthvdr.render.docx import render_tree_docx; print(render_tree_docx(Path('data-room'), Path('data-room-docx')))"
  # 0.25.0 DOCX
  python -m synthvdr render-docx --room .
  # PDF, both versions (0.25.0 also with --jobs 1)
  node <worktree>/synthvdr/render/pdf.mjs --src data-room --out data-room-pdf --scan-profile none
  ```

  The scripts in [`harness/`](harness/) take their scratch folder, as an absolute path, from the
  environment variable `RENDER_BENCH_DIR`, and stop with an error if it is unset.

## What is not like for like

- **Workers:** 0.21.0 has no worker option and always renders serially. 0.25.0 defaults to
  `min(4, cpus)`, which is 4 here. The `--jobs 1` row is the same-worker comparison.
- **Office scan profile not tested:** Halyard sets no `SCAN_PROFILE`, so only the pristine scan
  path ran. 0.22.0's fix for the 16× `office` scan bloat is not covered by this measurement.
- **Machine not idle:** a VM this benchmark did not start used about 80% of one core throughout,
  and a desktop Chrome was open. Load average was 3–7, well below the machine's capacity.
  The spread between runs is small (±0.2% for 0.21.0 PDF), and interleaving spreads any drift
  across both versions.
- **Memory:** 0.25.0 holds more memory at once (1.5 GB against 0.8 GB at four workers), because
  four documents are in flight.

## Output, and the reproducibility regression

- **DOCX:** byte-identical across versions and runs, and identical to the frozen room.
- **PDF, 0.21.0 and 0.25.0 `--jobs 1`:** byte-identical to each other on every run, and to the
  frozen `data-room-pdf/` (sha256 of the per-file hash list `557ff317ff81a970…`).
- **PDF, 0.25.0 default (`--jobs 4`):** a different tree on each of 5 runs, the 4 in `runs.csv`
  and one more checked by hand. Each run had 1 to 3 PDFs that differed from the frozen tree.
  Across runs the affected files were `17.1.1_information-memorandum-01` (twice),
  `1.1.1_constitutional-01`, `13.1.1_trust-deed-01` and `20.1.1_jv-agreements-01`.

**Correction, 5 December 2026.** The first version of this section said those files were
born-digital and that no scan was affected. That was wrong: all four are scans listed in
`_key/scanned.csv`. The overlap check that said otherwise compared against slot names still
carrying the file's Windows line endings (`\r`), so it matched nothing.

The difference is not pixel noise. In each affected scan one page, often but not always the last,
came back with its own top-left block (about 757×469 px) tiled across and down the whole page.
Everything else on that page was lost: on page 6 of `4.1.3_facilities-03`, clauses 12.1 to the
start of Schedule 1 were replaced by three copies of the page's first paragraphs. A planted
finding on such a page cannot be read from the scan at all.
The cause is two pages in one browser taking `captureBeyondViewport` screenshots at once; the
`office` profile was hit harder (5 to 7 of the 31 scans per run). **0.25.2 fixes it** by taking one
screenshot capture at a time across the pool, while born-digital PDFs stay parallel. With the fix,
two full Halyard renders at the default four workers matched the frozen tree byte for byte, in
45 s, and `tests/test_render_reproducible.py` now has a stress test that failed 3 of 3 times on
0.25.1. Halyard's own frozen tree matches the serial render, so the published room is clean.
