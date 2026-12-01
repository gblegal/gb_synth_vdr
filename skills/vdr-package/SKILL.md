---
name: vdr-package
description: Package a finished data room — build the deterministic subset, render optional DOCX/PDF trees, write the content manifest and freeze the room for release. Runs every QA gate in --strict mode; refuses to freeze a room with any failure or any skip.
---

# Package the room

Freezing a room is the point at which someone else — a tool, a benchmark run, a colleague —
starts trusting it. Everything in this skill exists to make that trust checkable rather than
assumed: every gate has actually run (not skipped), the answer key is reproducible in a
bounded subset, and the room carries a content hash that `/vdr-score` can use to prove which
room a tool's output was actually produced against.

## 1. Check for real failures first — not yet strict

```bash
python3 -m synthvdr.qa --room .
```

**Do not run `--strict` yet — this first pass is deliberately non-strict.** Gates 11 (subset
reconciliation) and 16 (render parity) SKIP until Steps 2 and 3 below build their inputs, and
`--strict` turns every skip into a failure; running it now would only tell you what you
already know you have not built yet, not something new, and there is no way to satisfy it
before Step 3 has even run. Fix anything this pass genuinely FAILs on before going further — a
real gate failure is never improved by building the subset or the renders on top of it. Once
this shows `0 failed` (whatever the skip count), move on to Step 2; the strict, no-skips check
that actually gates the freeze is Step 6, once every input exists for it to check.

## 2. Build the subset

```bash
python3 -c "
from pathlib import Path
from synthvdr.roomconf import load_room_conf
from synthvdr.schema import load_findings
from synthvdr.subset import build_subset

conf = load_room_conf(Path('room.conf'))
blind_total = conf.get_int('BLIND_TOTAL')
# The subset is a BOUNDED sample for a cheaper eval run, not a second full copy of the
# room — derived from the room's own size, never a fixed number that quietly stops being
# 'bounded' once a room grows past (or starts below) whatever was hardcoded here. Half the
# room, floored at 50, is a proper subset of anything bigger than ~100 documents; for a
# room already at or below that floor, `report.total == blind_total` below and the room IS
# the subset — check it, rather than assuming 'gate 11 passed' means 'this run was bounded'.
subset_total = min(blind_total, max(50, blind_total // 2))
report = build_subset(Path('.'), conf, load_findings(Path('_key/findings.yaml')), subset_total, Path('subset'))
print(report)
assert report.complete, report.errors
if report.total == blind_total:
    print(f'NOTE: subset/ is a full copy of the room ({blind_total} documents) — the room '
          'is at or below the floor for a genuinely bounded subset.')
"
```

The subset reproduces **every** finding with its full evidence chain, plus deterministic
filler up to `subset_total` above. The run is deterministic — re-running it over an unchanged
room produces a byte-identical subset. This is what turns gate 11's SKIP into a real check —
confirm it with Step 1's non-strict command again if you want to see it before Step 6's final
strict run.

## 3. Render (optional, but strict mode holds you to whichever you choose)

```bash
python3 -c "
from pathlib import Path
from synthvdr.render.docx import render_tree_docx
print(render_tree_docx(Path('data-room'), Path('data-room-docx')))
"
python3 -c "
from pathlib import Path
from synthvdr.render.docx import default_scanned_count, write_scanned_csv
from synthvdr.schema import load_findings
f = load_findings(Path('_key/findings.yaml'))
slots = write_scanned_csv(f, default_scanned_count(f), Path('_key/scanned.csv'))
print(str(len(slots)) + ' document(s) will render as scans:')
for slot in slots:
    print('  ' + slot)
"
```

In a long room, price the scans before rendering them. `scanned.csv` lists whole documents and
draws only on evidence, which in a long room is often a 20–45-page agreement:

```bash
python3 -m synthvdr pages --room . --estimate
```

It prints the listed documents' estimated pages and both scan trees' size, at the measured
~141KB per pristine scanned page and ~145KB per `office` page. If the combined render footprint
is more than the room can carry, say so to the user before rendering.

```bash
node "${CLAUDE_PLUGIN_ROOT}/synthvdr/render/pdf.mjs" \
  --src data-room --out data-room-pdf --scan-profile none
```

(Use the room's actual `BLIND_TREE` name from `room.conf` in place of `data-room` above if it
differs.)

`--scan-profile none` is the default and is spelled out rather than left implicit, because
the next sub-step adds a second render at a different profile and the pair only reads as a
pair if both say which one they are. It is the behaviour this renderer has always had: PNG
screenshots, a sub-degree rotation per page, nothing else.

**Write `_key/scanned.csv` before running `pdf.mjs`, not after** — the renderer reads it once,
at startup, and a room whose manifest arrives later just renders every page as live text with
no error. Those scanned pages are the only thing the PDF render adds that a tool cannot get
from the markdown directly: the named documents come out as rotated, image-only pages with no
selectable text, so a tool has to OCR them or lose the finding. `write_scanned_csv` draws only
from evidence documents, so OCR failure costs a planted finding rather than a filler document
nobody is scored on, and `default_scanned_count` decides how many — do not substitute a number
of your own here, for the same reason `/vdr-findings` calls `severity_targets` instead of
quoting a ratio.

A listed document is scanned **in full**, page by page — the unit is the document, not the
page, because a real data room scans whole documents and because mixing image pages with
live-text pages inside one PDF needs page-level splicing this toolchain has no library for.
Each page takes its own skew, which is what a sheet-fed scanner does.

One limit worth knowing: `pdf.mjs` looks for the manifest at a literal `_key/scanned.csv`
beside the blind tree rather than at whatever `KEY_ROOT` says — correct for the one
sanctioned layout `/vdr-scope` writes (`KEY_ROOT="_key"`) and it finds nothing under any
other. Read its final line: it names how many documents were scanned and how many image
pages that produced, and it exits non-zero naming any slot in the manifest that matched no
document — a slot that matches nothing renders that document as live text while the answer
key believes it is a scan.

### The degraded scan tree — opt in with `SCAN_PROFILE`

A pristine scan is a clean render, tilted, and OCR reads it at very nearly the confidence it
reads live text — measured on Project Frithcombe, where the 37 scans came through the PDF
tree *better* than the 763 born-digital documents beside them. A room that wants to measure
what a tool does when a scan is genuinely hard declares this in its own `room.conf`:

```
SCAN_PROFILE="office"
```

and `/vdr-package` then renders the room a **second** time, keeping both trees:

| tree | profile | what it is |
| --- | --- | --- |
| `data-room-pdf/` | `none` | pristine scans, as above |
| `data-room-pdf-scanned/` | `office` | the same documents, the scanned slots degraded |

**Budget for the second tree first:** keeping both trees doubles the PDF footprint on disk.
Each degraded page is flattened to a 2× JPEG before PDF embedding, so a 4-page scanned document
measures roughly **438KB** under `office` against **476KB–564KB** under `none` (~109–145KB/page)
— projecting to roughly **30MB** of degraded scans alongside **29MB** pristine on an 800-document
room (37 scans, ~203 pages), plus a second copy of the born-digital PDFs. `--reuse-digital` copies
the already-rendered born-digital PDFs straight from `data-room-pdf/` so only the scanned slots
render a second time. That extra tree is still opt-in rather than automatic: a room that says
nothing renders once, gains no second tree, and adds no extra bytes to distribute.

```bash
node "${CLAUDE_PLUGIN_ROOT}/synthvdr/render/pdf.mjs" \
  --src data-room --out data-room-pdf-scanned --scan-profile office \
  --reuse-digital data-room-pdf
```

**Do not render only the degraded tree, and do not overwrite the pristine one with it.**
Pristine-against-degraded is the only comparison that holds the extractor fixed, and that is
demonstrated rather than argued: Frithcombe's DOCX tree was compared against its PDF tree on
the reasoning that only the scans differ, and of the eleven documents that changed pile, ten
were not scans at all — the two trees differed in extractor as well. Both PDF trees come out
of the same renderer, so a difference between them is degradation and nothing else. One tree
alone cannot separate "the scan was hard" from "the extractor is different".

`_key/scanned.csv` decides which slots degrade, and it is written once, above, before either
render — do not move it, and do not re-write it between the two. Both invocations must read
the same manifest or the two trees are not the same room, and the renderer reads it only at
startup (see the warning above): a second invocation that ran before the manifest existed
would produce a `-pdf-scanned/` tree with no scans in it at all, which fails nothing.

`data-room-pdf-scanned` is not a free choice of directory name. It is the one name
`gate_16_render_parity` recognises alongside `data-room-pdf`, so rendering there brings the
degraded tree under the same both-directions parity check with no further wiring; rendered
under any other name it is invisible to every gate in the suite. `SCAN_PROFILE` accepts only
`none` and `office` — `room.conf` refuses anything else by name at load, because a typo that
fell through to "no degradation" would leave a pristine tree sitting in a directory named as
though it were degraded, and every number measured against it would be wrong rather than
missing.

Both are optional in the sense that you choose which toolchain(s) to use — DOCX needs only the
`docx` extra (`pip install -e ".[docx]"`), PDF needs Node, puppeteer and a local Chrome. But
**skipping both is not a real option at release**: gate 16 (render parity) prints `SKIP` when
no render tree exists at all, and Step 6's `--strict` run treats that skip as a failure, same
as any other. If a toolchain is genuinely unavailable in your environment, say so to the user
and stop here rather than force one — do not weaken `--strict` to work around it; a room
frozen without a passing render-parity check has not actually had that check run.

The render is non-destructive by design: it creates directories and writes/overwrites the
files it renders, but never deletes a stale render left behind by a since-renamed or
since-deleted source. If you rename or remove a source document after rendering, re-render
before Step 6's final gate run — gate 16 will catch the mismatch either way, in both
directions (a source missing its render, and a render missing its source), but it is your job
to fix it, not the renderer's to guess which side is right.

In a long room, once every PDF render exists, check what the agreements actually rendered to
(it reads the pristine `data-room-pdf/` tree):

```bash
python3 -m synthvdr pages --room .
```

One line per length band — min, median and max pages against the band's range, and how many fell
below it. It is not a gate; it is the check on `lengths.yaml`'s 500 words per page. Report any band
with documents below its range to the user rather than re-rendering.

## 4. Write the manifest

`_key/manifest.json` is what makes the room's provenance checkable. `content_hash` is
`sha256` over the sorted `rel_path + "\0" + sha256(bytes)` of every file in the blind tree,
and `/vdr-score`'s `check_provenance` compares it, as a plain string, against a tool
output's `room_hash`.

```bash
python3 -m synthvdr manifest --room .
```

**Run the command; do not reconstruct the hash.** This step used to carry the construction
as a code block to copy, which made it an algorithm kept in prose — and a hash built even
slightly differently does not fail loudly. It reports that a correct tool output came from a
different room, so a user could hand over a hash that can never verify, or (worse) score one
room's output against a completely different room's answer key and get a confident, precise,
meaningless number with nothing in the pipeline able to catch it. The construction now lives
in `synthvdr.manifest`, pinned by `tests/test_manifest.py`.

The command prints the hash and writes this shape — `content_hash` and
`documents`/`findings`/`built` are exactly the fields `check_provenance` and the tool-output
schema (`schemas/tool-output.schema.json`) expect:

```json
{
  "room": "Project Ashfell",
  "content_hash": "3f2504e0a1234567890abcdef0123456789abcdef0123456789abcdef012345",
  "documents": 812,
  "findings": 42,
  "built": "2026-06-01"
}
```

Pass `--built YYYY-MM-DD` if the manifest needs to be reproducible; it defaults to today.
When any sibling render tree (`data-room-docx/`, `data-room-pdf/`, `data-room-pdf-scanned/`) is
present on disk, `manifest` hashes each one and records it under a `"renders"` key inside
`_key/manifest.json`, printing each render's `content_hash` alongside the blind tree's.

**Hand the matching `content_hash` to whoever is going to produce the tool output that gets
scored against this room** — the blind tree's hash for a markdown run, or the render's hash for
a run over DOCX/PDF. It belongs in that output's own `room_hash` field
(`schemas/tool-output.schema.json`). When `room_hash` matches a recorded render, `/vdr-score` and
`score-classification` verify provenance against it and normalise `.pdf`/`.docx` paths back to
`.md` automatically. Without `room_hash`, `/vdr-score` still scores the run, but marks the whole
scorecard `UNVERIFIED` rather than silently assuming the output came from this room.

**A corrupted twin needs no step of its own.** `python3 -m synthvdr corrupt` writes the
twin's `manifest.json` as it builds the twin — its own hash over its own tree, since its
documents are renamed and misfiled and so its hash could never match this one. Hand *that*
hash to anyone running against `corrupted-heavy/`, and score with
`--key corrupted-heavy/answer-key.jsonl`; the scorer checks provenance against the manifest
beside the key it was given.

## 5. Build the classification answer key — eval rooms only

An exemplar room skips this step: it teaches the classifier and is never scored against,
and gate 19 passes it on exactly that basis. For an eval room (`ROOM_ROLE="eval"`), write
the key the room exists to carry:

```bash
python3 -m synthvdr answerkey --room .
```

The classifier's document list is read from `_key/classifier-vocab.txt` automatically —
`/vdr-findings` step 6 puts it there and `/vdr-build` checks every wave against it, so by
this point the labels should already be clean. Pass `--vocabulary <file>` only to override
that with a different list. A label outside the list is refused as author drift now rather
than scoring as a phantom classifier miss later; if a refusal reaches you HERE, a wave's
check was skipped, and the fix is the label, never widening the classifier's list to
accommodate a room that is about to measure it. An eval room with no vocabulary at all says
so on stderr and writes the key unchecked — legal, but not something to freeze without
noticing.

The command refuses a key that covers anything less than
the whole blind tree, and gate 19 in Step 6 rebuilds the same derivation in memory and
compares it with the file on disk — so a key that went stale after a late edit fails the
strict run rather than freezing into the release. An eval room that reaches Step 6 without
this step fails gate 19 by design; there is no waiver.

## 6. Verify in strict mode — the actual release gate

```bash
python3 -m synthvdr.qa --room . --strict
```

**This is the one point in this skill where `--strict` must show a clean result, and the only
check that actually licenses Step 7.** Every input the twenty-two gates check now exists —
the subset (Step 2), a render tree or an explicit decision not to build one (Step 3), and the
manifest (Step 4, itself a file under `_key/`, so gate 12 must confirm it has not leaked into
the blind tree same as every other answer-key artefact) — so `--strict` is now answerable, not
circular the way running it in Step 1 would have been. **Do not package a room with any
failure or any skip.** If anything fails or skips here, fix it or build the missing input (see
`/vdr-qa`'s "Common failures" section) and re-run this step until it is clean before Step 7.

## 7. Freeze

Commit and tag. Tell the user, in one line each: what to hand a tool under test
(`data-room/` — or `subset/` for a bounded run — plus `data-room-docx/`/`data-room-pdf/` if
built), and what must never leave the room (`_key/`, in full — the manifest included, since
`content_hash` alone reveals nothing but is still answer-key infrastructure).
