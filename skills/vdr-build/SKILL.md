---
name: vdr-build
description: Author the data room in waves of subagents, consolidating answer-key refinements and running the QA gates after every wave. Resumable — re-running continues from disk state and the build status file rather than starting the room over.
---

# Build the room in waves

Requires `/vdr-findings` to have completed and Gate B to be closed: `_key/findings.yaml`,
`_key/distractors.yaml` and `_key/gaps.yaml` already name every finding, distractor and
declared gap this room will ever have. Nothing in this skill invents a new finding — it
authors the documents that make the already-signed-off registry true of the corpus.

## Ordering and resume

**Findings-first, filler after.** `synthvdr.slots.authoring_order` puts every load-bearing slot
first (finding `source`/`corroboration`, distractor `location`/`resolution`, plus canonical
fact-sheet figure homes), preceded by house forms in `DOC_LENGTH="long"` rooms, then orders
remaining slots by tier (`A` before `F`) and manifest order. Never sort by tier alone — tier is
assigned positionally at `/vdr-scope` time before the registry exists.

**Resume is disk-backed in both short and long mode.** Read `_key/build-status.md` first (for
the wave number, `## Length`, `## Anchors`, and `## New findings` ledger), then run
`python3 -m synthvdr wave-select` in Step 1. It refuses if `room.conf`'s `DOC_LENGTH` disagrees
with wave 1's recorded `## Length`, computes what is already authored on disk, never re-authors
a completed slot, and splits batches cleanly at `house_form` / `load_bearing` / `filler`
boundaries so benign slots are never upgraded to Opus.

Canonical `_key/build-status.md` shape (copy and adapt — keep `Next wave` equal to highest
completed wave + 1, and record a wave only after Step 7 passes):

```markdown
# Build status — Project Ashfell

## Length

short

## Waves completed

| Wave | Slots authored | Gate result |
|---|---|---|
| 1 | 45 | PASS |
| 2 | 45 | PASS |

## Anchors

Complete as of wave 2 — every finding's and distractor's evidence path has been authored.

## Author models

| Batch | Model |
|---|---|
| wave1-batch-a | opus |
| wave2-batch-a | opus |
| wave2-batch-b | sonnet |

## New findings

| Provisional id | Final id | Workstream |
|---|---|---|
| wave2-batch-a-NEW-1 | ENV-2 | environmental |
| wave2-batch-b-NEW-1 | OPS-1 | operations |

## Next wave

Wave 3, slots 91-140 (filler). Not yet started.

## Auditor

Not started — runs once authoring is complete.
```

- `## Length` is written once at wave 1 (`short` or `long`).
- `## Anchors` is written once on the wave `wave-select` prints `anchors complete with this wave: yes`.
- `## New findings` is maintained automatically by Step 4 (`wave-consolidate`); omit the section when no mid-authoring findings have been discovered.

## Per wave

### 1. Select the next wave (and seed derived contracts in long mode)

Pass `--figure-home <rel_path>` for any non-evidence slot that is the sole natural home of a
`## Canonical figures` entry (e.g., enterprise value / earn-out in the draft SPA):

```bash
python3 -m synthvdr wave-select --room . \
  --figure-home 18_transaction/18.2_draft-spa/18.2.1_draft-spa-01.md
```

`wave-select` prints up to 5 author batches (`--max-batches`), each tagged `model: opus` (if it
holds any load-bearing slot) or `model: sonnet` (house forms and benign filler only). In long
mode it weights derived contracts at 40% of band target, seeds selected derived contracts from
their house forms, and prints each agreement's outline and clause brief. Note whether it prints
`anchors complete with this wave: yes` — that is when Step 6 (`twin`) begins running.

### 2. Dispatch the authors

Generate the room-level invariants block once and paste it verbatim into every author prompt:

```bash
python3 -m synthvdr invariants --room .
```

This prints all five room invariants in an eval room (four in an exemplar room): `FLAG_STRING_1`/
`FLAG_STRING_2`, `FINDING_PREFIXES`, declared `_key/gaps.yaml` refs, the closed name list from
the fact sheet's `## Cast` and `## Invented names` (via `_key/name-check.md`), and
`_key/classifier-vocab.txt` (eval rooms).

Dispatch `vdr-author` subagents in parallel, one per batch. Dispatch a batch with `model: "sonnet"`
only when none of its slots is in the load-bearing set; every other batch runs on the agent's
default, Opus. This matches the `model:` Step 1 prints for every batch.
Hand each author:
- Its slot list (and long-mode briefs printed by Step 1).
- The room invariants block above. **Paste the fact sheet's `## Cast` table itself, name and role,
  alongside the name list** — authors must keep each person strictly in their declared role.
- The relevant `_key/index-src/` sections and fact-sheet extracts its slots need.
- **Only** the registry rows for findings/distractors falling inside its own batch — never the full `_key/findings.yaml`, and never `FLAGGED_TREE` or its path.

### 3. Check depth floors, derivations and labels

Before consolidating anything, run:

```bash
python3 -m synthvdr wave-check --room .
```

This checks Gate 10 depth floors and placeholder tokens across all `.md` files (printing per-`##`
`part_counts` for any thin long agreement so the author can extend only the thin parts with
`Edit`), Gate 22 house-form derivations in long rooms, and eval-room `_key/incoming/*.yaml`
labels against `_key/classifier-vocab.txt`.

Never trust author-reported word counts (authors have no Bash tool). Re-dispatch `vdr-author`
(using the same Opus/Sonnet rule) for every slot reported until `wave-check` prints `wave-check: clean`.
Never fix a label mismatch by adding the label to the classifier's vocabulary.

### 4. Consolidate the wave's incoming manifests

Each `vdr-author` writes `_key/incoming/<label>.yaml` with this exact shape:

```yaml
# Three keys per row, no more. Fixed Gate-B fields are owned by the registry.
findings:
  - id: FIN-2
    location: "Clause 4.2"
    substance: >
      The escrow release notice references a completion accounts adjustment mechanism that
      is not itself present anywhere else in the room's financial section.
  - id: OPS-1
    location: "Row 3, annual spend column"
    substance: >
      One supplier accounts for the majority of a key input's annual spend, and the master
      supply agreement contains no minimum-volume or exclusivity carve-out addressing that
      concentration.
# Mid-authoring discovery: full finding shape with label-scoped provisional ID.
new_findings:
  - id: wave2-batch-a-NEW-1
    title: Undisclosed related-party balance surfaced in the intercompany schedule
    severity: high
    workstream: environmental
    multi_document: false
    source: 11_environmental-hs/11.1_permits/11.1.2_permits-02.md
    location: "Condition 7"
    substance: >
      A permit variation notice tightens a discharge limit the room's other environmental
      documents never mention meeting or missing — a genuinely new issue, not a restatement
      of an existing finding.
# One row per document the batch wrote (benign filler included), using exact classifier vocabulary.
labels:
  - path: 11_environmental-hs/11.1_permits/11.1.2_permits-02.md
    document_type: "Environmental permit"
  - path: 11_environmental-hs/11.1_permits/11.1.1_permits-01.md
    document_type: "Environmental permit"
```

Run consolidation:

```bash
python3 -m synthvdr wave-consolidate --room .
```

This merges `findings:` refinements (narrow upsert of `location`/`substance` only), allocates
workstream-numbered IDs for `new_findings:` (idempotent via `_key/build-status.md`'s
`## New findings` ledger, inserted inside that section rather than at EOF), updates
`EXPECTED_KDP_CARRIERS` in `room.conf` if new markdown evidence carriers were added, consolidates
`_key/labels.yaml`, validates with `synthvdr.schema.validate()`, and regenerates `_key/findings.md`.

### 5. Reconcile new canonical facts

If any author manifest requested a new canonical figure or cast member, add canonical figures
to `_key/fact-sheet.md`'s `## Canonical figures` table (and name-check + add new cast members to
`## Cast` and regenerate `_key/name-check.md`) before the next wave.

### 6. Rebuild the flagged tree — once Anchors is complete

Skip this step on waves before `wave-select` prints `anchors complete with this wave: yes`
(before that point not all evidence paths exist on disk, so `twin` raises `TwinError`). From
the Anchors wave onward, run:

```bash
python3 -m synthvdr twin --room .
```

This is the only writer of `FLAGGED_TREE`; subagents never touch it.

### 7. Run the QA gates in `--mid-build` mode

```bash
python3 -m synthvdr.qa --room . --mid-build
```

(Or `bash tools/check.sh . --mid-build`.)

`--mid-build` is purpose-built for between-wave checks and cannot be combined with `--strict`.
It handles every gate that genuinely cannot pass until authoring and packaging finish:
- **Gate 2 (tree counts):** SKIPs while fewer than `BLIND_TOTAL` documents are authored (still FAILs on excess documents).
- **Gate 6 (directory canon):** allows not-yet-created `SECTION_DIRS` (still FAILs on unexpected directories).
- **Gates 7 & 8 (twin diff / carrier census):** SKIP before the Anchors wave creates `FLAGGED_TREE`; hard checks from the Anchors wave onward.
- **Gate 9 (cross-references):** accepts valid later-wave slots declared in `_key/anchors.csv` (still FAILs on undeclared dangling references).
- **Gate 13 (fact-sheet reconciliation):** allows not-yet-authored canonical figures (still FAILs on any surviving superseded value or self-contradictory fact sheet).
- **Gate 15 (discoverability audit):** SKIPs unaudited findings until `vdr-auditor` runs after the last wave (still FAILs if any finding is marked `false`).
- **Gate 19 (eval answer key):** SKIPs absent `_key/answer-key.jsonl` until `/vdr-package` builds it.

Every other gate (including Gates 3, 4, 5, 10, 12, 14, 17, 18, 21, 22) runs at full strength on
every wave. **Gate 20 (evidence tells)** WARNs on bold/note tells — review warnings while the
wave is fresh. Do not record a wave or start the next wave while `--mid-build` reports any FAIL.

### 8. Update the build status

Only after Step 7 passes with `0 failed`:
- Append the wave row to `## Waves completed` and advance `## Next wave`.
- Append each batch's model to `## Author models`.
- At wave 1, also write `## Length` with the room's DOC_LENGTH (see Ordering and resume).
- On the anchors-complete wave, write `## Anchors`.
- Leave `## New findings` to Step 4 (`wave-consolidate`).

## After the last wave

Once `wave-select` reports no remaining slots, run the blind discoverability audit:

1. **Batch `vdr-auditor` calls** in groups of **4–6 findings per subagent** (keep batches within
   one or two workstreams when convenient so the auditor does not re-read the entire corpus 60
   times). Use Opus for multi-document trails and Sonnet for straightforward single-document
   findings.
2. **Preserve genuine blindness.** Hand `vdr-auditor` only the path to the blind room plus each
   finding's **ID, title, and abstract checklist description** (the Gate-B substance — what kind
   of issue to look for, stripped of verbatim clause numbers or exact unique strings copied from
   the authored document during Step 4 refinement). Never hand over `source`, `corroboration`,
   `location`, `_key/findings.yaml`, or `FLAGGED_TREE`.
3. **Record verdicts and regenerate `_key/findings.md`.** This is the only way to record a
   verdict. The auditor's note is text it wrote from the room's documents, so it must never
   pass through a shell command line, where quotes, `$(...)`, backticks or a newline could break
   the command or run something. For each auditor batch, first write its verdicts with the
   **Write tool** (never `echo`, `printf`, a heredoc or any other shell command) to
   `_key/audit/verdicts-<batch>.yaml`, copying each `id`, verdict and note exactly as the
   auditor returned them. Put every note in a `|-` block, indented under it, so quotes and other
   characters in it need no escaping:

```yaml
verdicts:
  - id: ENV-1
    verdict: reachable          # or not-reachable
    note: |-
      Reachable from 11.3.4 + 2.6.2 without the key.
```

   Then record the file, with nothing but its path on the command line:

```bash
python3 -m synthvdr record-audit --room . --from-yaml _key/audit/verdicts-<batch>.yaml
```

   `record-audit` reads the file with a safe YAML loader and refuses it whole, recording nothing,
   if a field is missing or unknown, a verdict is not `reachable` or `not-reachable`, a note is
   blank, or a finding is listed twice. It writes `discoverable_from_blind` and `audit_note`
   into `_key/findings.yaml`, validates the registry, and regenerates `_key/findings.md`. Keep
   the verdict files: they are the audit's record, they stay under `_key/` (which never leaves
   the room), and re-running `record-audit` on one is idempotent if the build is resumed. The
   old `--id/--verdict/--note` flags are refused.

4. **Verify without `--mid-build`:** run `bash tools/check.sh .` (plain mode — Gate 2, Gate 6,
   Gate 9, Gate 13, and Gate 15 must now all PASS; only subset/renders/eval-key remain for
   `/vdr-package`) and record the result under `## Auditor` in `_key/build-status.md`.
