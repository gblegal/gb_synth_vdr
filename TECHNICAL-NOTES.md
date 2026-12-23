# Technical notes

Installation, command surfaces, file formats, the test fixture, and — most importantly —
the limits of what this project actually checks. For what synth-vdr is, see
[README.md](README.md); for how it fits together, see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. Install and requirements

Python 3.9 or later. `PyYAML` is the only hard dependency; `python-docx` and the Node/PDF
toolchain are optional extras.

synth-vdr installs in two halves, and they must be the same version. The skills and agents
are a Claude Code plugin, served from this repository's own marketplace (`claude plugin
marketplace add gblegal/gb_synth_vdr`, then `claude plugin install synth-vdr@synth-vdr`).
The `synthvdr` Python package is installed separately, because every `/vdr-*` skill shells
out to `python3 -c "from synthvdr..."` or `python3 -m synthvdr...` and none of them work
until it is importable. The README's "Getting started" has the commands for using the
plugin; this section says why they are shaped that way, and how to install from a checkout
to work on it.

**Pinned to a release tag.** This is not a package on PyPI; `pip install synthvdr` installs
nothing of ours. Each release is tagged `synth-vdr--v<version>` (`make tag` makes and pushes
the tag), and the package is installed from GitHub at the tag matching the plugin version
`claude plugin list` reports. Not every release before 0.19.0 was tagged.

**Wheel packaging and console scripts.** As of 0.25.0, the wheel ships the default `domain/ma/`
pack and `schemas/*.schema.json` inside `synthvdr/` (resolved automatically via
`importlib.resources`, while editable checkouts and `tools/build-claude-skills.sh` bundles keep
reading the sibling `domain/` and `schemas/` directories). A plain
`pip install "git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v<version>"` works out of
the box without `-e`, and installs both `synthvdr` and `synthvdr-qa` console scripts alongside
`python3 -m synthvdr` and `python3 -m synthvdr.qa`. For DOCX renders, add the extra:
`pip install "synthvdr[docx] @ git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v<version>"`.

**Runtime plugin-vs-package version guard.** `synthvdr` and `synthvdr.qa` check version parity
on startup against `CLAUDE_PLUGIN_ROOT/.claude-plugin/plugin.json` (when set by Claude Code),
`SYNTHVDR_EXPECTED_VERSION` (when set), and the sibling `.claude-plugin/plugin.json` in an
editable checkout — refusing loudly (exit `2`) on mismatch instead of failing partway through a
build. Run `synthvdr version-check` to test parity explicitly.

**Pluggable domain packs.** A room can set `DOMAIN_PACK` in `room.conf` to either a bundled
pack name (default `"ma"`) or a filesystem path to a custom domain-pack directory. Domain packs
declare per-section `finding_prefix` values and optional `classifier_teams` / `teams_as_of`
metadata in `sections.yaml`, so custom domains run across QA, `answerkey`, and workflow
subcommands without modifying `synthvdr/`.

**A current pip.** The Python 3.9 that ships with macOS brings pip 21.2, which cannot do an
editable install of a project with no `setup.py` and fails with a `setup.py develop` error
that names neither cause. `python -m pip install --upgrade pip` in the new environment,
before anything else, fixes it.

**The environment has to be active where Claude Code starts.** The skills call `python3` by
name, so they get whichever one is first on the PATH of the shell `claude` was launched
from. Activate the environment, then start `claude` in the room folder. `tools/check.sh`
alone can be pointed at an interpreter explicitly, with `SYNTHVDR_PYTHON`; the skills'
inline Python cannot.

**From a checkout, to work on the plugin:**

```bash
pip install -e .              # the plugin's Python package (synthvdr) — required before any /vdr-* skill runs
pip install -e ".[dev]"       # adds pytest and ruff, for the test suite and the lint gate
pip install -e ".[docx]"      # adds python-docx, only if you want DOCX renders (see §5)
```

Those install into whichever Python you are already in, which assumes you have somewhere to
install *to*. On a system Python that marks itself externally managed they fail outright. If
you would rather not think about it, `make test` creates `.venv`, installs the package with
both extras into it, and runs the suite — see §4. `make venv` stops after the install, for
driving the CLIs by hand afterwards, and `make clean` removes the environment again.

**Create and `cd` into an empty directory for the room before you start.** `/vdr-scope` is
the first skill and writes into the **current working directory** — `room.conf`, `_key/`,
and eventually `data-room/` with up to 2,000 documents. Nothing in this plugin creates that
directory for you, and a 200+ document tree lands wherever your shell happens to be.

---

## 2. The two CLI surfaces

They are separate entry points with separate conventions; `python3 -m synthvdr.qa` never
executes `synthvdr/__main__.py`, because `synthvdr.qa` is a package with its own
`__main__.py`.

### `python3 -m synthvdr.qa` — the gate runner

```bash
python3 -m synthvdr.qa --room <room-dir> --strict     # verifies a finished room; use this at release
python3 -m synthvdr.qa --room <room-dir> --mid-build  # between authoring waves (cannot combine with --strict)
python3 -m synthvdr.qa --room <room-dir>              # plain diagnostic
```

**Prefer `--strict` at release and `--mid-build` between waves.** `--mid-build` handles the gates
whose inputs genuinely cannot exist before the last wave (Gates 2, 6, 9-later-wave via
`anchors.csv`, 13-unauthored-figures, 15-unaudited, 19-unbuilt-key) while still failing on every
real defect (excess docs, unexpected dirs, undeclared xrefs, surviving superseded values, or
unreachable findings). `--strict` treats every skip as a failure, and is what actually verifies a
room for release.

Other `python3 -m synthvdr` workflow subcommands used by `/vdr-findings`, `/vdr-build`, and
`/vdr-package` (`synthvdr/workflow.py`): `findings-check [--sync-carriers]`, `wave-select`,
`invariants`, `wave-check`, `wave-consolidate`, `twin`, `record-audit`, `subset`, `render-docx`,
and `write-scanned`.

Exit codes: **0** clean; **1** on any gate FAIL, or any SKIP under `--strict`; **2** if the
room could not even be loaded (a missing or malformed `room.conf`, or a malformed answer
key) — distinct from 1 so a caller can tell "the checks found a problem" from "the checks
never ran".

`tools/check.sh <room-dir> [args...]` is a thin wrapper around exactly this command; all
the logic lives in `synthvdr.qa` so there is one implementation and one set of tests.

It is copied into each room, and a room sits nowhere near whatever environment synthvdr was
installed into, so `python3` on the PATH there is often the wrong interpreter. The wrapper
checks it can import `synthvdr.qa` before running anything and, if it cannot, says so and
names the two ways out rather than emitting a `ModuleNotFoundError` traceback from inside the
package. Set `SYNTHVDR_PYTHON` to choose the interpreter explicitly:

```bash
SYNTHVDR_PYTHON=/path/to/.venv/bin/python bash tools/check.sh <room-dir>
```

### `python3 -m synthvdr score` — the scorer

```bash
python3 -m synthvdr score <tool-output.json> --room <room-dir> [--baseline <previous.json>]
```

Exit codes: **0** on success — *including* a run whose provenance could not be verified,
because the usual reason `_key/manifest.json` is missing is that the room has not been
through `/vdr-package` yet, and that is reported inside the scorecard rather than treated as
a failure. **2** if `room.conf` or the answer key could not be loaded; if the tool output
(or `--baseline` file) could not be read or parsed; if the tool output's `room_hash`
provably names a different room than the one being scored; or if `_key/adjudications.yaml`
exists but is malformed. All of these are grouped together because in every one of them, no
trustworthy scorecard was produced at all. **There is deliberately no exit code 1 here**:
unlike the gate runner, the scorer has no "ran fine, found problems" state — a scorecard
reporting poor recall is a successful run, so the only two outcomes are a trustworthy
scorecard and none at all.

### `python3 -m synthvdr manifest` — the room's content hash

```bash
python3 -m synthvdr manifest --room <room-dir> [--built YYYY-MM-DD]
```

Writes `_key/manifest.json` and prints the `content_hash` to hand to whoever produces the
tool output scored against the room. This is `/vdr-package` step 4, and it is a command
rather than a code block inside that skill because `check_provenance` compares the hash as a
plain string: a hash constructed even slightly differently does not fail loudly, it reports
that a correct output came from a different room. Finder's `.DS_Store` files are left out of
the hash, as they are out of every gate and build (`synthvdr.roomconf.FINDER_LITTER`): Finder
rewrites them whenever someone opens a folder, so hashing them would make a look at the room a
different room. A tree with none hashes as it always has. Exit **2** if `room.conf` cannot be
loaded, if the blind tree is missing (a manifest there would certify an empty room), or if
`findings.yaml` exists but is malformed.

`--built` exists because the clock is read at this boundary and nowhere deeper:
`synthvdr.manifest` takes the date as a value, so nothing inside the package reads a clock.
The corrupted twin's manifest, written by `corrupt`, carries no date at all — it must stay
byte-identical for a given room, seed and profile.

### `python3 -m synthvdr import-legora-review` — a Legora review, made scoreable

```bash
python3 -m synthvdr import-legora-review <report.md|.docx> --room <room-dir> --out <file.json> \
    [--cut subset|data-room|data-room-pdf|data-room-docx] [--tool NAME] [--drop-unknown]
```

Reads the report Legora's `review-a-test-data-room` skill saves (`legora/README.md`) and
writes a tool output for `score`. Legora cites the path it saw — a mount, the tree it was
uploaded as, `.pdf` or `.docx` on a rendered cut — and `prematch` joins on exact `.md`
paths, so every citation is cut back at the first folder in `SECTION_DIRS` and a render is
mapped to its `.md`. The `# Files read` list is cut off before parsing: left in, it would
be read as part of the last issue and pre-match every finding. `--cut` names the folder that
was uploaded (default `BLIND_TREE`); any path the report names that the cut does not hold
stops the import, listed, because that is how a wrong cut or a stale copy shows itself, and
`--drop-unknown` imports the rest instead. So does a report whose paths name a different
tree from `--cut`, or that cites `.pdf` or `.docx` files the cut holds none of; the refusal
names the `--cut` to pass. A path from the answer-key side — under `_key/`
or any `flagged` folder — is refused always: that run read the answers. An issue citing more
than 20 documents is refused unless `--allow-wide-issues`, because it is almost always a list
of paths read as part of the issue. Documents the files-read list leaves out are reported,
never refused. `room_hash` is stamped from `_key/manifest.json` only when every path resolved
*and* the report's title names the room: rooms share their folder names, so paths alone
cannot tell one room from another. A report is read as UTF-8, or as UTF-16 when it carries a
byte-order mark, as Word's "save as text" writes it. Exit **2** on any refusal, an unreadable
report or room, an `--out` that is a folder, or an `--out` inside any tree of the room —
compared case-folded, and covering every cut, not only the uploaded one — which would change
the tree it was written into.

### `python3 -m synthvdr export-key` — the key, for a Legora explain project

```bash
python3 -m synthvdr export-key --room <room-dir> --out <new-folder>
```

Writes `findings.md`, `distractors.md` and `flagged/` — only the flagged documents that
carry a finding's evidence or a distractor — into a folder that must not exist yet and must
sit outside the room altogether, since a cut such as `subset/` is uploaded for review. That
folder is the whole upload for `explain-a-planted-finding`. Exit **2** if it exists, sits
inside the room, or the flagged tree lacks a document it needs.

---

## 3. File formats

Four JSON Schemas ship under `schemas/` (and inside the installed wheel), all enforced at load
time by `synthvdr/jsonschema.py`:

- **`schemas/findings.schema.json`** — the answer-key findings document
  (`_key/findings.yaml`).
- **`schemas/distractors.schema.json`** — the answer-key distractors document
  (`_key/distractors.yaml`).
- **`schemas/tool-output.schema.json`** — the shape a tool's output is read in as for
  `/vdr-score`: JSON with `tool`, an optional `room_hash` (the packaged manifest's content
  hash, for provenance verification), and a `findings` list of
  `{title, severity, documents, summary}`. `severity` is a closed enum — **`critical`,
  `high`, `medium` or `low`**, and nothing else. Of the four finding fields only `summary`
  is optional; `title`, `severity` and `documents` are all required, and no additional
  properties are accepted at either level.
- **`schemas/classification-output.schema.json`** — the wrapped JSON shape for
  `synthvdr score-classification` (`tool`, optional `room_hash`, and non-empty
  `classifications` records; per-record extra fields are allowed so classifier manifests load
  cleanly). Bare JSONL manifests are also accepted and verify provenance whenever records carry
  a consistent `room_hash`.

A lenient markdown fallback is also accepted — one `##`/`###`/`####` heading per finding —
but **a tool that genuinely found nothing must say so with the JSON format's explicit empty
`"findings": []`.** An empty or prose-only markdown file is treated as unparseable, not as a
zero-finding run, because the two are not distinguishable from the file alone.

YAML is canonical for the answer key; `_key/findings.md` is generated from it and must never
be hand-edited.

### `_key/manifest.json`, and the twin's own

Two manifests, one hash construction (`synthvdr.manifest.compute_content_hash`). The
packaged room's carries `room`, `content_hash`, `documents`, `findings` and `built`. The
corrupted twin's — written at the twin's root by `corrupt`, beside its rewritten answer key
— carries `room`, `content_hash` (over the twin's own tree), `documents`, `seed` and
`derived_from` (the clean room's `content_hash`, where the room has been packaged). It
carries **no `built` date**, deliberately: the twin is byte-identical for a given room, seed
and profile, and a clock would break that.

The twin needs a hash of its own because it *is* a different room — its documents are
renamed, misfiled, noised and truncated, so a run against it can never carry the clean
room's `content_hash`. `score-classification --key corrupted-heavy/answer-key.jsonl` checks
provenance against `corrupted-heavy/manifest.json`, the manifest beside the key it was
given. Before the twin had one, every twin run scored `UNVERIFIED` — the one provenance
state that cannot be checked, and so the state a mismatched run hides in.

### Render trees: recorded in the room's manifest, never in one of their own

A render tree — `data-room-docx/`, `data-room-pdf/`, `data-room-pdf-scanned/` — is a real tree
of bytes with a stable fingerprint as of 0.13.0, and as of 0.22.0 its fingerprint is recorded in
the room's own `_key/manifest.json` under a `renders` key by `python3 -m synthvdr manifest`.
`check_provenance` accepts a `room_hash` that matches `content_hash` **or** any recorded render
— naming which render it matched — and `score` / `score-classification` then normalise the
`.pdf`/`.docx` extension back to `.md` automatically.

```json
"renders": {
  "data-room-docx": {"content_hash": "…", "documents": 800, "extension": ".docx", "synthvdr": "0.22.0"},
  "data-room-pdf":  {"content_hash": "…", "documents": 800, "extension": ".pdf", "synthvdr": "0.22.0", "scanned": 37},
  "data-room-pdf-scanned": {"content_hash": "…", "documents": 800, "extension": ".pdf", "synthvdr": "0.22.0", "scanned": 37, "scan_profile": "office"}
}
```

A render tree never carries a `manifest.json` of its own, and `derived_from` does not apply to a
render tree at all: once a render's fingerprint is recorded in the room's own manifest, "which
room is this a render of" is answered by where the record lives.

**A manifest cannot live inside a render tree, because it cannot be true of the tree containing
it.** `compute_content_hash` hashes every file under the root, so a manifest written into the
tree is hashed by the very number it carries. Measured on an 800-document PDF render: the tree
hashes `0b754e72…9657f3` without it and `bfb69832…5432bbab` with it, so the recorded hash
describes a tree that stopped existing the moment it was written. The twin escapes this only by
layout — `corrupted-light/manifest.json` sits *beside* `corrupted-light/data-room/`, outside the
hashed root. A render tree has no wrapper: `data-room-pdf/` **is** the tree, mirroring
`data-room/` exactly, which gate 16 checks in both directions.

A skip rule would work — `room_fingerprint` already takes a `skip` callback, and skipping
`manifest.json` reproduces the original hash — and is rejected anyway. It holds only while every
implementation, in every language, agrees to skip the same filename forever; a reader who did not
know the rule would compute a different and equally sincere hash. The construction is documented
above as load-bearing across every released room, and a silent exemption to it is the wrong
direction.

**A set of accepted hashes is not a weakening of the check.** It stays a string equality against
a list written at *render* time. That timing is the whole point: a manifest generated when a run
is scored would hash the tree the run had just read — a comparison of the tree against itself,
which can never fail, reporting "verified" while verifying nothing. Entries are content-derived,
so nothing matches by accident, and a run over another room's render still matches neither
`content_hash` nor any entry and is refused exactly as today. What it stops is the scorer being
wrong about the set of trees a room legitimately ships.

**Each entry records what produced it**, because render bytes depend on the renderer.
`normalisePdfMetadata` normalises metadata, not page composition, so a different Skia can still
lay pages out differently and produce a different but entirely legitimate fingerprint. Without
the renderer recorded, a mismatch after a browser upgrade is indistinguishable from a real
provenance failure — which is the confusion this whole mechanism exists to prevent.

**Nothing changes for released rooms.** A manifest with no `renders` key behaves exactly as
today, and a room whose trees came from a pre-0.13.0 renderer stays correctly `UNVERIFIED`: those
bytes carried per-file wall-clock and are not reproducible, so there is nothing honest to record.
No migration should paper over that.

Two consequences come with it. Because the scorer can tell from `room_hash` that an output came
from a named render, it normalises the `.pdf`/`.docx` extension back to `.md` itself — the
render's slots are the room's slots, which gate 16 guarantees — retiring the hand-written scoring
copy a render run used to need. And `read_content_hash` stays untouched: it answers the twin's
`derived_from` question, which is a different one.

### `_key/adjudications.yaml`

Scoring is two-stage. Stage one is deterministic: a tool that cites a finding's source or
corroboration documents is matched to that finding — to *every* finding whose evidence it
cites, not just one, because a single report can legitimately evidence more than one planted
finding and the cited paths say so plainly. Stage two is LLM adjudication of what is left,
performed by the `/vdr-score` skill and passed back as adjudication rows, so the scoring
logic stays deterministic and every judgement is recorded rather than re-derived.

Those rows live in `_key/adjudications.yaml`, which is **auto-loaded from the room** the same
way `findings.yaml` and `distractors.yaml` are. There is deliberately no `--adjudications`
flag, so there is only one convention for how an answer-key artefact reaches the CLI. It is
applied only to the primary tool output, never to `--baseline`: adjudications reference
`tool_index` positions in one specific findings list, and a baseline run is ordinarily a
different tool output entirely.

### How recall and precision are counted

Recall is the count of *distinct* findings matched by anything, over the total findings in
the key. Precision is the count of reports that matched *at least one* finding, over the
total reports — so two correct reports of the same finding score precision 1.0 (both were
right), not 0.5 (as if one were a duplicate mistake), while still crediting that finding
towards recall only once. A multi-document finding's partial-trail check is computed over
the *union* of documents cited by every report matched to it, so a trail split across two
reports is still a complete trail.

---

## 4. The XS fixture and the end-to-end test

`fixtures/xs-room/` is the hand-authored **answer key** for an XS room (4 findings, 2
distractors) checked into this repository: `room.conf`, `_key/fact-sheet.md`,
`_key/findings.yaml`, `_key/distractors.yaml`, `_key/name-check.md` and a sample tool output
(`tool-output-sample.json`) — six files, no documents yet.

`tests/conftest.py`'s `build_fixture_room()` is what turns that key into an actual
40-document room: generating filler prose above every slot's depth floor, deriving the
flagged tree, and building the 10-document subset.

`tests/test_end_to_end.py` then runs `build_fixture_room()` and:

- runs every gate against the room it produces;
- proves each gate is load-bearing by breaking the room in one specific way per gate and
  checking the *right* gate catches it;
- scores the sample output and confirms it reports exactly recall 75%, precision 75% and one
  false alarm (`DX-1`);
- rebuilds the room in a separate process under a different `PYTHONHASHSEED` and compares
  byte-for-byte, which is the only way to observe a set/dict-ordering dependence.

It is the closest thing this project has to a smoke test for the whole pipeline:

```bash
make test                                     # creates .venv on first use, runs everything
make test ARGS="tests/test_end_to_end.py -v"  # ARGS reaches pytest unchanged
make lint                                     # the same ruff check CI runs
```

CI runs the suite on Python 3.9, 3.11 and 3.13, and runs `ruff check .` as a
separate job. The rule set lives in `pyproject.toml` under `[tool.ruff.lint]`
rather than in either caller, so `make lint` and CI cannot disagree about what
passing means — and the comment there says why it is named rather than
inherited from whichever ruff version resolves.

Or drive pytest yourself, if you manage your own environment:

```bash
pip install -e ".[dev]"    # pytest is in the dev extra, not a base dependency
python3 -m pytest tests/test_end_to_end.py -v
```

To try the CLI surface by hand against a built copy of it:

```bash
python3 -m synthvdr.qa --room <built-room-dir> --strict
python3 -m synthvdr score fixtures/xs-room/tool-output-sample.json --room <built-room-dir>
```

---

## 5. Optional render toolchains

A room is markdown at heart, and a tool can be evaluated against clean markdown alone.
`/vdr-package` can additionally render:

- **DOCX**, via `synthvdr.render.docx` (requires the `python-docx` package — install with
  the `docx` extra: `pip install -e ".[docx]"`), into `<blind-tree>-docx/`.
- **PDF**, via `synthvdr/render/pdf.mjs`, a separate Node process (requires Node and a local
  Chrome/Chromium for Puppeteer), into `<blind-tree>-pdf/`.

Both are deterministic and idempotent: no RNG, no clock, no clock-derived filenames.

`/vdr-package` writes `_key/scanned.csv` — one `slot` per row — immediately before running
`pdf.mjs`, via `synthvdr.render.docx.write_scanned_csv`, and every page of each named
document is then re-rendered as an image-only page, slightly rotated, so a tool under test
has to OCR it. `default_scanned_count` sets how many documents (a quarter of the room's
markdown evidence, rounded, never zero while there is any), and `scanned_slots` chooses
which — drawn only from evidence documents, so OCR failure costs a planted finding rather
than a filler document nobody is scored on. Its absence is not an error; the render simply
produces live text throughout.

`pdf.mjs` takes a `--scan-profile` flag, defaulting to `none`. `none` is exactly the
behaviour above: a scanned slot's pages become PNG screenshots, rotated only, with no other
degradation — this is the compatibility guarantee the existing test suite relies on.
`office` additionally re-encodes each page as JPEG at a derived quality, applies a CSS filter
chain (contrast, brightness, blur), and composites a derived-seed grain overlay, so the page
carries the artefacts a real office scanner leaves and a tool under test has to OCR through
rather than merely read past a rotation.

Building the `office` tree is **wired into `/vdr-package`, and opt-in**. A room declares

```
SCAN_PROFILE="office"
```

in its own `room.conf`, and Step 3 of the skill then invokes `pdf.mjs` twice — once with
`--scan-profile none` into `<blind-tree>-pdf/`, once with `--scan-profile office` into
`<blind-tree>-pdf-scanned/` — from the room's own directory, after `_key/scanned.csv` exists
and using the room's actual `BLIND_TREE` name in place of `data-room`:

```bash
node "${CLAUDE_PLUGIN_ROOT}/synthvdr/render/pdf.mjs" \
  --src data-room --out data-room-pdf-scanned --scan-profile office \
  --reuse-digital data-room-pdf
```

`SCAN_PROFILE` is optional and deliberately not in `REQUIRED_KEYS`, exactly like `ROOM_ROLE`:
a room that omits it renders once and is completely unaffected — no second tree, no extra
bytes, and gate 16 checks the `-docx`/`-pdf` trees alone. `load_room_conf` accepts only the
names `pdf.mjs` itself implements (`synthvdr.roomconf.SCAN_PROFILES`, held in step with the
renderer's own table by `test_pdf_mjs_scan_profiles_match_python_exactly`) and rejects
anything else **by name at load**, rather than leaving the renderer to refuse it after the
pristine tree has already been built. `pdf.mjs` also refuses unknown CLI flags instead of
silently falling back to `none`. That rejection is the load-bearing half: a typo falling
through to "no degradation" would leave a pristine tree sitting in a directory named as though
it were degraded, and every number measured against it would be wrong rather than missing.

**Size and speed (updated in 0.22.0).** Previously, applying CSS filters directly inside
`page.pdf()` forced Chrome to composite at 2488px and embed lossless Flate RGB plus an alpha
mask (9.05MB for a 4-page degraded document, ~16x the pristine 564KB — known issue #1, now
retired). `pdf.mjs` now flattens each degraded page to a 2× JPEG before PDF embedding, so Chrome
embeds `/DCTDecode` streams with no alpha mask (~438KB for a 4-page agreement, ~109–145KB/page,
roughly matching pristine scans at ~30MB on 203 pages). `pdf.mjs` also uses a bounded reusable
page pool (`--jobs`, default up to 4), waits for inline DOM/image paint instead of `networkidle0`,
accepts `--scanned-csv` for non-default `KEY_ROOT` layouts, and supports `--reuse-digital` so the
`office` pass copies already-rendered born-digital PDFs rather than re-rendering them. The second
tree remains opt-in so rooms that never run an OCR comparison do not carry a duplicate PDF tree.

**The pool shares one browser, so screenshots take turns (0.25.2).** From 0.22.0 to 0.25.1, two
workers capturing scanned pages at once corrupted each other's screenshot: a page came back as its
own top-left block (~757×469px) tiled over the whole page, and the rest of that page's text was
lost. On Project Halyard at the default four workers, 1 to 3 of the 31 scans were hit on every run,
a different set each time; under `office`, 5 to 7. `withCaptureLock` in `pdf.mjs` now runs every
screenshot capture (the scan capture and the `office` compositor) one at a time across the pool,
while born-digital `page.pdf()` calls, which never differed, stay parallel. It costs nothing: two
full Halyard renders at `--jobs 4` matched the frozen tree byte for byte in 45s, against 47s
before. `test_concurrent_scans_render_the_same_bytes_as_a_serial_render` renders twelve six-page
scans at `--jobs 8` twice against a serial render; it failed 3 of 3 times on 0.25.1. Measurement
and correction history: `docs/benchmarks/render-speed-0.21-vs-0.25/`.

That output directory name — `<blind-tree>-pdf-scanned/` (e.g. `data-room-pdf-scanned/`) —
is not a free choice: it is the one name `gate_16_render_parity` (`synthvdr/qa/renders.py`)
recognises, alongside `<blind-tree>-pdf/`. The gate checks whichever render trees it finds on
disk and SKIPs any that are absent — so a room without the degraded tree passes gate 16 on the
`-docx`/`-pdf` trees alone, and building `-pdf-scanned` afterwards brings it under the same
both-directions parity check without any further wiring. Rendering into a sibling directory
rather than overwriting `<blind-tree>-pdf/` also keeps the pristine `none` tree on disk
alongside it — the pristine tree is kept because pristine-against-degraded is the only pairing
that holds the extractor fixed while OCR quality is what varies (spec §6).

**Scanned pages are clipped between lines, not on a fixed grid.** `renderScannedDocument`
measures every text line's box (`Range.getClientRects`, one rect per visual line) and takes each
page's clip boundary from `pageCutsFrom` — the foot of the last line that fits entirely — so a
line straddling a boundary moves whole onto the next page instead of being sliced through its
glyphs. A page that ends early to avoid a slice carries whitespace at its foot, and the last page
runs to a full page height past where the content stops, both of which is what a real sheet
scanner produces. CSS cannot do this job: `break-inside: avoid` applies to paged media, while this
path screenshots a scrolling viewport and slices it by pixel offset, so the declaration is inert.

Measured with the test suite's own OCR instrument: pristine token survival on
`05_commercial/5.1_customer-contracts/5.1.1_customer-contracts-01` went from **0.8824 to 1.0000**,
the six lost tokens having been one sliced line. **Adopting it means a deliberate re-render** —
every scanned page's bytes change, so a room already frozen at a tag will not reproduce its
published `content_hash` from this renderer. Rooms take the fix when they are next built; nothing
re-renders an existing room automatically.

**The unit is the document, not the page.** The manifest briefly carried a `slot,page`
pair, and `pdf.mjs` read every row, stored it, and then honoured only page 1 — a row naming
page 3 parsed cleanly and did nothing, silently. Since a real data room scans whole
documents, and since mixing image pages with live-text pages in one PDF needs page-level
splicing this toolchain has no library for, the unit became the document and the dead column
went. A listed slot is scanned in full, page by page, each page taking its own skew from
`rotation_for(slot, page)`. `pdf.mjs` still reads a stale two-column manifest — the first
cell is the slot either way — and says so rather than ignoring the dead column.

That change is about geometry, not lost content, and the distinction is worth stating
because it is easy to assume otherwise: the old single `fullPage: true` screenshot did reach
every page, because Chrome flowed the one tall image across as many PDF pages as it needed.
A 2,629-word deed renders as 5 image pages under both the old and the new code, at
near-identical file size. What the old form did was rotate that document-tall image about
its own centre, so the sideways displacement grew with the document's length — roughly ±46px
at the extremes of that deed against ±10px per page now, and worse the longer the document,
clipping the margins at top and bottom. Every page also shared one angle, which is why
`rotation_for`'s page argument was effectively dead: it was only ever called with 1.

Two limits remain. `pdf.mjs` resolves the manifest to a literal `_key/scanned.csv` beside
the blind tree rather than reading `KEY_ROOT`, which is right for the one sanctioned layout
(`KEY_ROOT="_key"`) and finds nothing under any other. And there is no scanned page in the
DOCX tree at all: scanning is a PDF-only mechanism. A slot that matches no document under
the blind tree is reported and exits non-zero, never skipped in silence — an unmatched slot
renders that document as live text while the answer key believes it is a scan.

The two renderers share the rotation formula, and the ATX-heading rule, by direct port rather
than by importing across a language boundary — so they agree on the same `(slot, page)` pair
and on what a heading is. Both ports are pinned by cross-language tests that read the shipped
`pdf.mjs` and run it under `node` (`test_pdf_mjs_rotation_matches_python_exactly`,
`test_pdf_mjs_headings_match_python_exactly`); they SKIP, never silently pass, where `node`
is unavailable.

Both renderers are optional and **non-destructive** — they only create or overwrite the
files they are responsible for, and never delete a stale render — and neither is imported at
core build time, so a missing `python-docx` or missing Node/Chrome never blocks generating
or QA-checking a room.

**Both render trees are byte-reproducible: the same source tree rendered twice produces
identical bytes, so a rendered tree can carry a meaningful `content_hash`.** (For the PDF tree at any `--jobs`
setting, that holds from 0.25.2; see the pool paragraph above.) That is not free,
because `compute_content_hash` (§ the manifest) hashes raw file BYTES, and both renderers
stamped something into their output that moved between runs. Chrome writes `/CreationDate` and
`/ModDate` to the second, plus `/Producer` (the Skia build) and `/Creator` (the user-agent,
which names the host OS) — 792 distinct timestamps across the 800 files of one real render, and
different bytes again on a different Chrome or a different machine. python-docx's XML is
already fully deterministic, but the zip member mtimes were the build's wall clock.

Both are now pinned to 1980-01-01T00:00:00Z — the earliest instant a zip timestamp can carry,
so the DOCX side has no choice and the PDF side is set to match. `/Producer` and `/Creator` are
dropped rather than given fixed values: every Info dictionary entry is optional, and a document
that declines to name its producer says something true where one naming a Chrome build it may
not have been rendered by does not. puppeteer's `page.pdf()` exposes no metadata options, so
`pdf.mjs` takes the bytes back and rewrites the Info dictionary itself — which, because that
dictionary sits at the head of a Skia-written file, means rewriting every offset in the
cross-reference table and the `startxref` pointer too. `tests/test_render_reproducible.py`
renders twice into two directories and compares the hashes; it does not take the pinning on
trust.

Until this held, there was **no honest way to provenance-verify a run over a render tree**.
Writing a `manifest.json` for a render tree after the fact hashes the very tree the run just
read, so the check compares the tree against itself, can never fail, and prints "verified"
while verifying nothing. Now `python3 -m synthvdr manifest` records each present render tree's
fingerprint under `"renders"` in `_key/manifest.json` at package time (Step 4, immediately after
Step 3's renders), and `score` / `score-classification` verify runs against it directly (§3).

**`gate_16_render_parity` checks filename parity only, in both directions — it never opens a
rendered file to compare content.** Whenever a render tree is present it confirms every
blind-tree document has a same-named render and every render has a same-named source, and it
reports the two directions distinctly: "3 sources with no render" (a renderer that has not
run) and "2 renders with no source" (a stale leftover) are different problems with different
fixes. It SKIPs loudly, never silently, when neither render tree exists. A render whose
*content* has drifted from its markdown source — a stale render left behind after the source
was edited — is not something this gate can see. Re-render after any source edit rather than
relying on gate 16 to catch it.

---

## 6. Limits

**The flagged-tree ownership marker is a safety interlock against misconfiguration, not a
security control.** `synthvdr.twin` (and, under their own marker names, `synthvdr.subset`
and `synthvdr.index_build`) refuses to delete a non-empty directory it did not create,
proven by a marker file it writes at that directory's root on every build. This stops a
mistyped `room.conf` path from silently destroying an unrelated directory; it does **not**
stop a deliberate attacker, since anyone able to plant the marker file could already delete
the directory themselves. The marker must be a **real file, never a symlink**, and is
matched by **exact, case-sensitive name** — a symlink at that name, or a same-named entry
differing only in case, does not count as the marker, on any filesystem.

**Renders are DOCX and PDF only — there is no XLSX render.** A room that plants evidence
inside a spreadsheet-shaped document (a register, a schedule) still ships that evidence as
markdown; `gate_16_render_parity` covers the two render trees above and has no XLSX
equivalent to check.

**The name-collision check reduces risk; it does not eliminate it.** `/vdr-scope`'s
WebSearch-based check, and `gate_14_unchecked_names`'s corpus-wide safety net behind it, can
only ever prove a *hit* — that a search returned something. **A search returning nothing is
not proof that no such company, brand, product, site or domain exists**: dormant companies,
recently deregistered entities and non-English-language markets will not reliably surface in
a web search. Gate 14's entity-suffix pattern can also both miss a genuine unchecked name
with an unlisted suffix, and — for any suffix whose own upper- or lower-case spelling happens
to coincide with an ordinary English or business word — flag ordinary prose that never named
a company at all. This project's own domain pack tripped exactly that case during the first
end-to-end run: a document heading containing "draft SPA", the standard M&A shorthand for a
Share Purchase Agreement, was read as the Italian "S.p.A." corporate suffix. It was fixed by
matching that one suffix in its exact canonical case only — which carries its own cost: the
list holds `SpA` undotted, so the dotted **`S.p.A.`**, which is how an Italian company most
often writes it, matches nothing and passes gate 14 unflagged. (The dotted `L.P.` added in
0.25.1 does match: the pattern now closes on "no word character next" rather than a word
boundary, which a final full stop never has. `S.p.A.` could be added the same way.)
`synthvdr.names.ENTITY_SUFFIXES`
still carries a small, closed list of corporate-suffix tokens, and any future addition to it
should be checked against the same question before being matched case-insensitively. Treat a
clean check as lowered risk, never as a guarantee.

**Two narrowings of that pattern, and what each gives up.** `Limited` is the one suffix on
the list that is also an ordinary English adjective, and it was reading ordinary prose as
company names — "a Private Limited Company", "Independent Limited Assurance Report", and
Companies House's own "Private Company Limited by Shares". It is now declined in front of a
**closed list** of the words the adjective qualifies (`synthvdr.names._ADJECTIVAL_CONTINUATIONS`).
The list can only ever be one word behind the next ordinary phrase, which leaves a false
positive — deliberately, because the broader rule that would need no list ("any capitalised
word after the suffix ends the name") also swallows `<Unchecked Name> Limited Retirement
Benefits Scheme`, and a counterparty named only in that shape would pass in silence.
Separately, `abbreviates_a_cast_name` drops a candidate that is a trailing sub-phrase of a
name already on the cast list, reading `Ltd`/`Limited` and `Inc`/`Incorporated` as one
suffix — an org chart's box too narrow for "Helmswick Imaging Limited" holds "Imaging Ltd",
and masking cannot help because the full name is not in the text to remove. What that gives
up is a genuinely unchecked entity whose *whole* name is a tail of a checked one; the tail
is by construction the generic end of an invented name, and a one-word or bare-suffix cast
row, which would make the rule dangerous, is already rejected by `malformed_cast_entries`.
Note the direction — only a candidate no **longer** than the cast entry is excused, so the
rejected walk that let a cast "Holdings Limited" cover a different "Ashfell Trading Holdings
Limited" stays rejected.

**A suffix read out of an ordinary English word in the other direction: `Incorporated`.**
The participle is one of the commonest words in a data room, and while the suffix was
matched case-insensitively a capitalised phrase running into it — "Ashfell Advanced
Materials Limited incorporated in 2004" — returned one over-long token. That is worse than a
spurious candidate: it is a *corrupted* one, the real name plus a trailing word, which then
gets searched, recorded in the name check and reported by gate 14 under a name that appears
nowhere in the document. The remedy is one register milder than `SpA`'s: the initial letter
must be capitalised and the rest is still matched in any case, so `Incorporated` and the
all-caps `INCORPORATED` of an execution block both still read, and only the all-lower-case
participle does not. Sentence-initial "Incorporated in 2004, the company ..." has no
capitalised word in front of it and could never have matched. **What it gives up** is a
genuine name whose suffix is written all in lower case — a typo shape rather than a document
shape, and the safe direction. It is also why the rule sits in the pattern rather than in a
filter over the matches: with `incorporated` no longer a suffix the regex backs off to the
shorter match and returns the correct name, where discarding the over-long token would have
turned a false positive into a miss.

**Coverage of invented names depends on the fact sheet declaring them.** The automatic scan
only catches a capitalised phrase ending in a corporate suffix, and the `## Cast` table only
covers people. A brand, product line, site or domain name reaches the check *only* through
the fact sheet's `## Invented names` table. Omit a row there and nothing downstream ever
checks that name — it passes Gate A unchecked, and gate 14 cannot catch it either, because
gate 14 only watches for corporate-suffix shapes.

**Determinism is a claim about structure, not about prose.** Every *structural* artefact this
project generates — the slot manifest, the section/subsection layout, the index, the flagged
tree's derivation from the blind tree, the subset selection — is required to be
byte-identical across repeated runs and across processes (no RNG, no clock, no bare
`hash()`; see `tests/test_end_to_end.py`'s cross-process, cross-`PYTHONHASHSEED` build
comparison). The *prose* inside a document that a `vdr-author` subagent actually writes is
not: two builds of the same room can legitimately produce different wording for the same
finding, and that variation is exactly what the QA gates — leakage sweeps, depth lint, the
carrier census, discoverability — are there to check, in place of a byte-for-byte comparison
that would be both impossible to satisfy and beside the point.

**Depth lint is a floor, not a quality signal.** Gate 10 catches accidental thinness (nobody
finished writing the document) and residual template artefacts (a placeholder marker left
behind). It does **not** catch deliberate padding: repeated boilerplate, YAML front matter,
fenced code blocks and long cross-reference lists all inflate the word count and all pass.
Two metric caveats apply to any band quoted against it — markdown table pipes tokenise as
words, so table-heavy documents read 15–25% longer than their prose, and CJK characters are
counted at half weight rather than as a single token.

Gate 21 (§7) now catches one kind of padding — it fails when more than 10% of a 2,000+-word
document's words sit in repeated paragraphs of 30+ tokens (verbatim repeats of an earlier
paragraph) — and nothing else: a paraphrased restatement, front matter and long cross-reference
lists still pass.

**Gate 20 reads form, never meaning, and so it only warns.** It was calibrated on one room,
Project Frithcombe, by scoring its flags on the pre-fix room against the lines the fix
(on that room's `fix/section-05-tells` branch) actually took bold off: 123 lines flagged, 60% of
them lines the fix changed, catching 67% of what it changed. The thresholds and that measurement
live together in `synthvdr.qa.tells.THRESHOLDS`. Four kinds of bold it cannot judge. A
counterparty's own demand or position bolded in its own letter — a trustee's, a regulator's,
an insurer's — is legitimate, and the fix kept it; a mark-up that shows the other side's
insertions in bold is convention. The gate reports both, for a human to wave through. The
other two pass unreported: bold sharing fewer than three words with the finding's title and
substance (a spotlight on a bare "**45 days**" or "**£0.25m**", roughly a third of what the
fix removed), and a wholly bold line of figures, which reads as a subtotal (Frithcombe's
bolded "Other income — insurance recovery on the 2025 recall", and its 1.6, among them).

**Two shapes of bold that are structure, added in 0.25.1 from Project Halyard.** A bold party
name ending in a partnership suffix ("**Fallowmere Capital Fund III LP**") is a party label,
as a company name ending "Limited" always was; `LP`, `L.P.` and `SCSp` are now in
`ENTITY_SUFFIXES`, which also lets gate 14 see an unchecked fund name for the first time. And
a run of wholly bold lines of one shape — the same item marker, closing on the same
punctuation, at least three, with no plain line of that shape anywhere in the document — is
a form's questions, not emphasis: Halyard's ICO breach report bolds all its questions, and
the one sharing three words with a finding was flagged. Measured on every room with an answer
key (six: the room before Cairn, Cairn, Frithcombe, Tarnwold, Halyard and one other; and
Frithcombe before its fix), the two changes take Halyard's five flags to none and move no
other flag: the pre-fix Frithcombe still shows all 123. The run rule excuses lines in seven
documents across those rooms: six set out questions and answer them in turn (replies to
enquiries, a consultation FAQ, a transfer assessment, the ICO form), and one is a ROPA log
whose every "Total for the year" line is bold. What it gives
up: three or more bold sentences that are the only lines of their shape in a document, as in
a note whose prose is all tables and bullets but for three bold conclusions, pass unreported.

**A pointer's direction is only as good as the documents' header dates.** `document_date`
takes a "Dated"/"Date:" line or the first full date in a document's first 25 lines, and a
header whose first date is a period start, a quoted expiry or a filing date turns a pointer
round: Frithcombe's IP register reads as 2020, so the 2021 distribution agreement's note to
it reads backward, though the fix removed it as a forward signpost. Same-dated documents are
reported as lateral and not counted; a document with no readable date falls back to the
answer key, where pointing at a finding's `source` is backward. Only a wholly italic
paragraph is a note: an index number cited in ordinary prose, as a Q&A answer's "copies are
at 7.2.1", is never a pointer, which is right for Q&A and means a signpost written in roman
text passes. A forward pointer to a document at least half the section's notes cite — the
IP register, the draft SPA — is the section's habit and is not counted either, which costs a
note that singles out a hub the section also cites by habit: only the rest of that note, if
it has any, is still counted.

---

## 7. Long-form documents

`DOC_LENGTH="long"` in `room.conf` (fixed at Gate A) writes every agreement-bearing slot at its real
length. Spec: `docs/superpowers/specs/2026-09-29-long-form-documents-design.md`.

**Bands** (`domain/ma/lengths.yaml`), at 500 words per page — the conservative end of the 450–525
measured on this renderer's agreement prose in Project Frithcombe:

| Band | Pages | Floor | Target | Subfolders |
|---|---|---|---|---|
| heavy | 35–45 | 17,500 | 20,000 | draft SPA, facilities, pension trust deed, leases |
| principal | 20–30 | 10,000 | 12,000 | commercial contracts, licences, hosting, constitutional, JV, share schemes, security, hedging, W&I, insurance policies |
| mid | 10–15 | 5,000 | 6,000 | employment contracts, processor agreements, settlements, guarantees |
| short | 4–8 | 2,000 | 2,500 | NDAs, IP assignments |

**Where the numbers came from.** Length by type: CUAD v1 (510 EDGAR commercial contracts), the
Stanford Material Contracts Corpus, ContractNLI (NDAs), MAUD (152 merger agreements, median ~51k
words), the Model Commercial Lease (16.7k–22.8k words, 54–74 pages) and the Companies Act model
articles (~7.2k words); UK practitioner ranges where no corpus exists, which are estimates. EDGAR
omits schedules and redacts terms, so CUAD's medians are floors on real length, not targets.

**Anatomy** (`domain/ma/anatomy.yaml`): the clause checklists are CUAD's 41 categories restated as
English-law headings; the SPA's part shares follow MAUD's measured split (definitions 10–17%, target
warranties 15–26%, covenants 20–29%, boilerplate 9–13%), adapted to a UK warranties schedule, tax
covenant and limitations schedule. No corpus text is in this repository.

**Gate 21's threshold (0.10) and paragraph floor (30 tokens).** Duplicate-paragraph share, measured
29 September 2026 at the 30-token floor: MAUD max 0.020 (5 agreements), Model Commercial Lease and
NVCA forms max 0.004 (4), Frithcombe max 0.000 (127 documents of 2,000+ words by `wordcount`),
Tarnwold max 0.068 (512); an SPA with its second half repeated 0.331, one paragraph pasted five
times 0.167. The floor is 30 tokens, not 15: at 15, Tarnwold's 1.4.7 — a compilation of six
conformed J30 stock transfer forms, 2,343 words — scored 0.350 on its 19–26-token boilerplate, which
is legitimate form repetition, not padding, and raising the threshold past it would have blinded the
gate; form boilerplate in the material measured runs under 30 tokens; drafted clauses mostly run
longer, so padding is still caught. Re-run with
`tools/calibrate_repetition.py DIR...`; the shipped gate, both rooms read-only, on 2026-09-29:

```text
path/to/frithcombe/data-room: n=127 median=0.000 max=0.000 above 0.1: 0
path/to/tarnwold/data-room: n=512 median=0.000 max=0.068 above 0.1: 0
```

**Cost.** Simulated waves at 40,000 weighted words per author and five authors per wave: about 2, 5
and 19 waves for S, M and L (simulated; more if the findings registry pulls agreements forward). A
long M room is ~790k words of target text against ~235k in a short one. House forms save ~12% at M
and ~18% at L, nothing at XS or S.
