# synth-vdr

A Claude Code plugin that invents a complete, fictional M&A data room, hides a known set of
problems inside it, and proves those problems can genuinely be found — so you can measure
how well a document-review AI does at finding them.

## Why it exists

To know how good a diligence tool really is, you need a data room where you already know
every answer. Real data rooms are out: they are confidential, and you cannot hand one to a
vendor to benchmark against. Made-up rooms usually fail the other way — whoever wrote the
room simply declares what the answers are, and nobody ever checks that a reviewer working
from the documents alone could actually have found them.

synth-vdr builds the room and the marking scheme together, then checks the marking scheme
against the room. A separate reviewer is sent into the documents without being told where
anything is. If it cannot find a planted problem, that problem does not count as findable,
and the room does not pass.

## What you get

- **The room a tool sees** — a realistic seller-side data room, organised into the usual
  twenty diligence workstreams, anywhere from 40 documents up to 2,000.
- **Agreements at their real length, if you ask.** By default a room's contracts run to a few
  pages. Set `DOC_LENGTH="long"` at scoping (it is fixed at Gate A) and every agreement is
  written at the length its type really runs to — 4 pages for an NDA, 20–30 for a commercial
  contract, 35–45 for an SPA, lease or facility — with the target's own customer contracts
  derived from its standard terms, as in a real room. It costs roughly three and a half times
  the authoring.
- **The answer key** — every planted problem: what it is, how serious it is, and which
  documents carry the evidence.
- **The same room, annotated** — an identical copy in which each document carrying a
  planted problem has the answer written at the foot of it, for reviewing the room by eye.
- **Deliberate red herrings** — things that look alarming and are entirely fine, so you can
  measure false alarms as well as hits.
- **A small sample room** — a smaller, reproducible cut of the room that still contains
  every planted problem, for a quicker or cheaper evaluation run.
- **A scorecard** — run a tool over the room, hand its output back, and get recall,
  precision, false alarms, and a comparison against a previous run.
- Optionally, Word and PDF versions of every document, including pages rendered as scans so
  a tool has to read them the hard way.

## How it works

Six commands, run in order. Each stops when its own job is done; nothing runs ahead of you.

1. **`/vdr-scope`** — asks you roughly one question (a sector you have in mind, or shall it
   invent one?), then makes up the deal: the companies, the people, the sites, the numbers
   and the dates. It also searches the web for every invented name, to check it has not
   accidentally landed a fictional scandal on a real business. **You sign this off before
   anything else happens.**
2. **`/vdr-findings`** — decides what is wrong with this business: the planted problems,
   how serious each one is, which documents will carry the evidence, and which red herrings
   sit alongside them. This is the marking scheme, and it is fixed before a single document
   is written. **You sign this off too.**
3. **`/vdr-build`** — writes the documents, in batches, using a team of subagents. Each
   writer sees only its own handful of documents and writes them as ordinary seller-side
   paperwork: no note to the buyer, no highlighting, nothing that gives the game away. The
   evidence-carrying documents are written first, so an interrupted build never leaves a
   problem half-planted. Stop it and start it again and it picks up where it left off.
4. **`/vdr-qa`** — runs twenty-two automated checks over the room: that the answers have not
   leaked into the documents, nor been signposted by bold or by notes pointing from one
   piece of evidence to the next, that nothing is a half-finished stub, that every figure
   agrees with every other, and that each planted problem really was reachable by a
   reviewer who was never told where to look.
5. **`/vdr-package`** — re-runs those checks in their strictest form, builds the sample
   room, optionally renders Word and PDF, and stamps the room with a fingerprint so a
   scorecard can never be attributed to the wrong room. It refuses to release a room with
   any check failing — or even skipped.
6. **`/vdr-score`** — marks a tool's output: how many planted problems it found, how many
   of its reports were right, how many red herrings it fell for, and whether it has
   improved on the last run. It also marks a classification tool's filing against the
   room's classification answer key — right type, right pile, and where the misfiled
   documents went — and `python3 -m synthvdr corrupt` writes a deliberately dirtied twin
   of the room (messy filenames, misfiled documents, OCR-style noise, truncation) with a
   key that follows the mess, so a tool is never scored only against a suspiciously
   clean room.

## What this is not

This is not a real data room, and it must never contain real client, deal or personal data.
Every company, person, brand, product, site and domain name in it is invented for the room.
It is a test rig for evaluating software — not a precedent bank, and not a store of real
documents.

## Getting started

You need Claude Code and Python 3.9 or later. The plugin comes in two halves, and both must
be the same version: the skills, which Claude Code installs from this repository, and the
`synthvdr` Python package those skills run, which you install yourself. A skill running
against an older package fails on an import it cannot find.

**1. Install the plugin.** This repository is its own plugin marketplace:

```bash
claude plugin marketplace add gblegal/gb_synth_vdr
claude plugin install synth-vdr@synth-vdr
claude plugin list
```

The last command shows the version you now have (for example `0.25.1`).

**2. Install the Python package at the same version.** Every release is tagged
`synth-vdr--v<version>`. Give the package an environment of its own:

```bash
python3 -m venv ~/.venvs/synth-vdr
source ~/.venvs/synth-vdr/bin/activate
python -m pip install --upgrade pip
pip install "git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v0.25.1"
synthvdr version-check
```

The last command prints the installed package version and verifies parity against any active
plugin manifest (`CLAUDE_PLUGIN_ROOT`). Standard wheel installs ship the `domain/` packs and
`schemas/` inside the package via `importlib.resources` (so `-e` is no longer required outside
local development), and expose both `synthvdr` and `synthvdr-qa` console scripts alongside
`python3 -m synthvdr`. The pip upgrade is there for the Python 3.9 that ships with macOS,
whose pip is too old for PEP 621 installs.

**3. Start a room.** Make an empty folder, start Claude Code in it with the environment
active, and run `/vdr-scope`:

```bash
mkdir my-room && cd my-room
source ~/.venvs/synth-vdr/bin/activate
claude
```

The skills call `python3` by name, so it has to be the environment's; that is what the
`source` line is for. The room is written into the folder Claude Code starts in and can run
to thousands of files, so the empty folder matters. Everything after `/vdr-scope` follows the
six steps above.

### Updating to a new release

Refresh the marketplace, update the plugin, then move the package to the matching tag. Put
the version `claude plugin list` now shows in place of `<version>`:

```bash
claude plugin marketplace update synth-vdr
claude plugin update synth-vdr@synth-vdr
claude plugin list
source ~/.venvs/synth-vdr/bin/activate
pip install "git+https://github.com/gblegal/gb_synth_vdr@synth-vdr--v<version>"
```

Restart Claude Code afterwards: a running session keeps the skills it started with.

Working on the plugin itself, from a checkout? See
[TECHNICAL-NOTES.md](TECHNICAL-NOTES.md) §1.

## Further reading

- [ARCHITECTURE.md](ARCHITECTURE.md) — how the pieces fit together, with a diagram of the
  workflow.
- [TECHNICAL-NOTES.md](TECHNICAL-NOTES.md) — installation, commands, file formats, the test
  fixture, and the known limits of what this project can check.
- [legora/README.md](legora/README.md) — reviewing a room with Legora and scoring what it
  hands back.

## Licence, and where the vocabulary came from

This project is MIT-licensed — see [LICENSE](LICENSE).

The document types in a room's classification answer key (`_key/labels.yaml`, and the
`answer-key.jsonl` built from it) are not this project's own vocabulary. They belong to the
downstream classifier, gb-docclass, and that classifier's list is derived in part from the
[SALI LMSS](https://github.com/sali-legal/LMSS) — the Legal Matter Specification Standard
published by the SALI Alliance, and MIT-licensed:

> Copyright (c) 2022 SALI Alliance™

Part of the classifier's list began as an LMSS node and was renamed to English-law terms;
the rest was written from scratch, because LMSS reaches pensions, environmental, ESG and
operations barely or not at all. The full provenance — each type's LMSS name and
identifier, the pinned LMSS commit, and what was deliberately not used — is recorded in
gb-docclass, in `profiles/SOURCES.md` and `profiles/sali-mapping.tsv` there.

Nothing in this repository is a copy of LMSS. The type names appear here only as labels a
room's authors write and as worked examples in the tests, and the `--vocabulary` file that
constrains them is supplied by whoever runs the build. If this project ever ships that list
itself, the SALI notice above moves into a `NOTICE` file alongside the copied material,
which is what the MIT licence asks for.

Naming SALI here identifies the source of the vocabulary. It is not a claim of endorsement
or certification by the SALI Alliance, and neither this project nor gb-docclass's taxonomy
is a conformant LMSS implementation.

The length bands and agreement outlines behind `DOC_LENGTH="long"` were calibrated against
public contract corpora — CUAD and MAUD from The Atticus Project, and the Stanford Material
Contracts Corpus, all CC BY 4.0. This repository carries only statistics derived from them and the
names of CUAD's clause categories, restated in English-law terms; none of their contract text.
