"""Deterministic build, findings, and packaging workflow helpers.

Algorithms that skills used to paste as multi-line `python3 -c "..."` fences
live here instead — tested directly, shared by short and long rooms, and
exposed as `python3 -m synthvdr <subcommand>` commands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import yaml

from .answer_key import consolidate_wave_labels, labels_outside_vocabulary, load_vocabulary
from .domain import domain_root_for_room, load_domain
from .houseforms import (
    authored_paths,
    derivation_problems,
    families,
    house_form_of,
    house_form_paths,
    ready_slots,
    seed,
)
from .lengths import Lengths, brief_for, load_lengths
from .names import cast_list
from .roomconf import RoomConf, doc_length, room_files
from .schema import (
    FindingSet,
    consolidate_wave_incoming,
    derive_prefix_for_workstream,
    evidence_outside_sections,
    load_bearing_paths,
    load_distractors,
    load_findings,
    parse_new_findings_ledger,
    render_findings_md,
    validate,
)
from .slots import Slot, authoring_order, batch_by_budget, batch_by_count, read_anchors_csv, read_slot_manifest


class WorkflowError(Exception):
    """A workflow step could not proceed safely."""


_NEW_FINDINGS_HEADER = (
    "## New findings\n\n"
    "| Provisional id | Final id | Workstream |\n"
    "|---|---|---|\n"
)


def parse_recorded_doc_length(status_text: str) -> Optional[str]:
    """Read the `## Length` token recorded in `_key/build-status.md`, or None."""
    if "## Length" not in status_text:
        return None
    after = status_text.split("## Length", 1)[1]
    tokens = after.split()
    if not tokens:
        return None
    token = tokens[0].strip("`*_")
    if token.startswith("##"):
        return None
    return token


def check_doc_length_lock(room: Path, conf: RoomConf) -> Tuple[str, Optional[str]]:
    """Verify `room.conf`'s DOC_LENGTH agrees with `_key/build-status.md`.

    DOC_LENGTH is fixed at Gate A; changing it mid-build would hold already-
    written agreements to the wrong floor. Raises WorkflowError on mismatch.
    """
    current = doc_length(conf)
    key_root = room / conf.get_relative_path("KEY_ROOT")
    status_path = key_root / "build-status.md"
    recorded = (
        parse_recorded_doc_length(status_path.read_text(encoding="utf-8"))
        if status_path.is_file()
        else None
    )
    if recorded is not None and recorded != current:
        raise WorkflowError(
            f"room.conf now says DOC_LENGTH {current!r}, but this room was built "
            f"{recorded!r} from wave 1 — every agreement already written is held "
            "to the wrong floor. Restore room.conf or stop and ask the user."
        )
    return current, recorded


@dataclass(frozen=True)
class WaveBatch:
    number: int
    model: str
    slots: List[Slot]
    weighted_words: int
    load_bearing: Set[str]
    briefs: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class WaveSelection:
    mode: str
    recorded_length: Optional[str]
    batches: List[WaveBatch]
    seeded: List[str]
    remaining_load_bearing: List[str]
    anchors_complete: bool
    total_slots: int
    done_before: int


def select_wave(
    room: Path,
    conf: RoomConf,
    *,
    figure_homes: Iterable[str] = (),
    budget: int = 40_000,
    batch_size: int = 45,
    max_batches: int = 5,
    seed_derived: bool = True,
    domain_root: Optional[Path] = None,
) -> WaveSelection:
    """Select the next wave's author batches from disk state.

    Works uniformly in short mode and long mode (disk-backed resume in both).
    Batches never straddle the boundary between house forms, load-bearing
    slots, and benign filler, so benign slots are never silently upgraded to
    Opus just for sharing a boundary batch with a finding slot. In long mode,
    derived contracts are weighted at `DERIVED_CONTRACT_FACTOR` because they
    start from a seeded copy of their house form rather than a blank page.
    """
    mode, recorded = check_doc_length_lock(room, conf)
    key_root = room / conf.get_relative_path("KEY_ROOT")
    blind = room / conf.get_relative_path("BLIND_TREE")

    anchors_path = key_root / "anchors.csv"
    if not anchors_path.is_file():
        raise WorkflowError(f"missing {anchors_path} — run /vdr-scope first")
    slots = read_slot_manifest(anchors_path)

    findings_path = key_root / "findings.yaml"
    distractors_path = key_root / "distractors.yaml"
    findings = load_findings(findings_path) if findings_path.is_file() else FindingSet([], "")
    distractors = load_distractors(distractors_path) if distractors_path.is_file() else []
    load_bearing = load_bearing_paths(findings, distractors) | set(figure_homes)
    slot_paths = {s.rel_path for s in slots}

    seeded: List[str] = []
    parents: Dict[str, str] = {}
    lengths: Optional[Lengths] = None

    if mode == "long":
        resolved_domain = domain_root if domain_root is not None else domain_root_for_room(conf)
        pack = load_domain(resolved_domain)
        lengths = load_lengths(resolved_domain, pack)
        fams = families(slots, lengths)
        hf_paths = house_form_paths(fams)
        parents = house_form_of(fams)
        order = authoring_order(slots, load_bearing, hf_paths)
        done = authored_paths(blind, slots, fams, lengths)
        weights = {
            s.rel_path: lengths.weight_for(s.rel_path, derived=s.rel_path in parents)
            for s in slots
        }

        def group_of(slot: Slot) -> str:
            if slot.rel_path in hf_paths:
                return "house_form"
            if slot.rel_path in load_bearing:
                return "load_bearing"
            return "filler"

        raw_batches = batch_by_budget(
            ready_slots(order, done, fams),
            weights,
            budget=budget,
            max_batches=max_batches,
            group_of=group_of,
        )
        selected = {s.rel_path for batch in raw_batches for s in batch}
        if seed_derived and selected:
            seeded = seed(blind, fams, only=selected)
    else:
        order = authoring_order(slots, load_bearing)
        done = {s.rel_path for s in slots if (blind / s.rel_path).is_file()}
        remaining = [s for s in order if s.rel_path not in done]
        weights = {s.rel_path: 1 for s in slots}

        def group_of(slot: Slot) -> str:
            return "load_bearing" if slot.rel_path in load_bearing else "filler"

        raw_batches = batch_by_count(
            remaining, max_per_batch=batch_size, max_batches=max_batches, group_of=group_of
        )
        selected = {s.rel_path for batch in raw_batches for s in batch}

    batches: List[WaveBatch] = []
    for number, batch in enumerate(raw_batches, start=1):
        batch_lb = {s.rel_path for s in batch if s.rel_path in load_bearing}
        model = "opus" if batch_lb else "sonnet"
        briefs: Dict[str, str] = {}
        if lengths is not None:
            for s in batch:
                b = brief_for(s.rel_path, lengths, parents)
                if b:
                    briefs[s.rel_path] = b
        batches.append(
            WaveBatch(
                number=number,
                model=model,
                slots=batch,
                weighted_words=sum(weights[s.rel_path] for s in batch),
                load_bearing=batch_lb,
                briefs=briefs,
            )
        )

    left = [
        f"{p} (waits for its house form)"
        if p in parents and parents[p] not in done
        else p
        for p in sorted((load_bearing & slot_paths) - done - selected)
    ]
    return WaveSelection(
        mode=mode,
        recorded_length=recorded,
        batches=batches,
        seeded=seeded,
        remaining_load_bearing=left,
        anchors_complete=not left,
        total_slots=len(slots),
        done_before=len(done),
    )


def format_wave_selection(selection: WaveSelection) -> str:
    """Format a WaveSelection for `/vdr-build` Step 1."""
    lines = [
        f"DOC_LENGTH {selection.mode}"
        + ("" if selection.recorded_length else " — record it under ## Length with this wave"),
        f"Progress: {selection.done_before}/{selection.total_slots} slots already authored",
    ]
    if not selection.batches:
        lines.append("No remaining slots to author — ready for vdr-auditor.")
    for batch in selection.batches:
        if selection.mode == "long":
            header = (
                f"## Author {batch.number} — {len(batch.slots)} slot(s), "
                f"{batch.weighted_words:,} weighted words — model: {batch.model}"
            )
        else:
            header = (
                f"## Author {batch.number} — {len(batch.slots)} slot(s) — model: {batch.model}"
            )
        lines.append(header)
        for slot in batch.slots:
            suffix = " — load-bearing" if slot.rel_path in batch.load_bearing else ""
            lines.append(f"- {slot.rel_path} (tier {slot.tier}){suffix}")
            brief = batch.briefs.get(slot.rel_path)
            if brief:
                lines.append("  " + brief.replace("\n", "\n  "))
    if selection.mode == "long":
        lines.append(f"seeded {len(selection.seeded)} derived contract(s) from their house forms")
    lines.append(
        "anchors complete with this wave: "
        + (
            "no — load-bearing slots still to come: " + ", ".join(selection.remaining_load_bearing)
            if selection.remaining_load_bearing
            else "yes"
        )
    )
    return "\n".join(lines)


def format_author_invariants(room: Path, conf: RoomConf) -> str:
    """Compose the room-level invariants block pasted into every vdr-author prompt."""
    from .qa.structural import parse_gaps_allowlist

    key_root = room / conf.get_relative_path("KEY_ROOT")
    gaps_path = key_root / "gaps.yaml"
    gaps = (
        sorted(parse_gaps_allowlist(gaps_path.read_text(encoding="utf-8")))
        if gaps_path.is_file()
        else []
    )
    name_check_path = key_root / "name-check.md"
    names = sorted(cast_list(name_check_path, kind=None)) if name_check_path.is_file() else []

    vocab_path = key_root / "classifier-vocab.txt"
    vocabulary = sorted(load_vocabulary(vocab_path)) if vocab_path.is_file() else []
    invariant_count = "five" if vocabulary else "four"

    lines = [
        f"Room invariants, all {invariant_count} of which a gate checks:",
        f"- Never write these two strings into any document: {conf.get('FLAG_STRING_1')!r}, "
        f"{conf.get('FLAG_STRING_2')!r}.",
        f"- Never use a token shaped like a finding ID as an in-room reference. The prefixes in "
        f"play are: {conf.get('FINDING_PREFIXES')}.",
        f"- The only slot references that may be left unresolved are: {', '.join(gaps) or 'none'}. "
        "Every other reference you write must point at a slot the index declares.",
        f"- Every entity, brand, product, site or domain name you use must already be one of "
        f"these: {', '.join(names)}. Invent no others.",
    ]
    if vocabulary:
        lines.append("")
        lines.append(
            f"Every `document_type` you record must be one of these {len(vocabulary)} names, "
            "copied exactly — the answer key matches them by exact string equality, and the "
            "nearest phrasing scores as a miss the classifier never made:"
        )
        lines.extend(f"  {entry}" for entry in vocabulary)
    return "\n".join(lines)


@dataclass(frozen=True)
class WaveCheckReport:
    depth_issues: List[str]
    thin_parts: Dict[str, List[Tuple[str, int]]]
    derivation_issues: List[str]
    label_issues: Dict[str, List[str]]

    @property
    def clean(self) -> bool:
        return not (self.depth_issues or self.derivation_issues or self.label_issues)


def check_wave(
    room: Path, conf: RoomConf, *, domain_root: Optional[Path] = None
) -> WaveCheckReport:
    """Run all post-wave author checks: depth floors (plus long-mode part
    counts for thin agreements), long-mode house-form derivations, and eval-room
    label vocabulary compliance."""
    from .qa.depth import depth_problems
    from .text import part_counts

    key_root = room / conf.get_relative_path("KEY_ROOT")
    blind = room / conf.get_relative_path("BLIND_TREE")
    resolved_domain = domain_root if domain_root is not None else domain_root_for_room(conf)
    pack = load_domain(resolved_domain)
    mode = doc_length(conf)
    lengths = load_lengths(resolved_domain, pack) if mode == "long" else None

    anchors_path = key_root / "anchors.csv"
    if not anchors_path.is_file():
        raise WorkflowError(f"missing {anchors_path}")
    tiers = read_anchors_csv(anchors_path)
    md_files = [p for p in room_files(blind) if p.suffix == ".md"] if blind.is_dir() else []

    depth_issues = depth_problems(
        md_files, tiers, pack, conf.get("FLAG_STRING_1"), lengths
    )

    thin_parts: Dict[str, List[Tuple[str, int]]] = {}
    if mode == "long" and depth_issues:
        by_name = {p.name: p for p in md_files}
        for issue in depth_issues:
            filename = issue.split(":", 1)[0].strip()
            path = by_name.get(filename)
            if path is not None:
                rel = path.relative_to(blind).as_posix()
                if lengths is not None and lengths.row_for_rel_path(rel) is not None:
                    thin_parts[rel] = part_counts(path.read_text(encoding="utf-8"))

    derivation_issues: List[str] = []
    if mode == "long" and lengths is not None and blind.is_dir():
        slots = read_slot_manifest(anchors_path)
        fams = families(slots, lengths)
        for derived, house in sorted(house_form_of(fams).items()):
            derived_path = blind / derived
            house_path = blind / house
            if derived_path.is_file() and house_path.is_file():
                house_text = house_path.read_text(encoding="utf-8")
                derived_text = derived_path.read_text(encoding="utf-8")
                for problem in derivation_problems(house_text, derived_text):
                    derivation_issues.append(f"{derived}: {problem}")

    label_issues: Dict[str, List[str]] = {}
    vocab_path = key_root / "classifier-vocab.txt"
    incoming_dir = key_root / "incoming"
    if vocab_path.is_file() and incoming_dir.is_dir():
        vocabulary = load_vocabulary(vocab_path)
        labels = {}
        for path in sorted(incoming_dir.glob("*.yaml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for row in doc.get("labels") or []:
                labels[row["path"]] = row["document_type"]
        label_issues = labels_outside_vocabulary(labels, vocabulary)

    return WaveCheckReport(
        depth_issues=depth_issues,
        thin_parts=thin_parts,
        derivation_issues=derivation_issues,
        label_issues=label_issues,
    )


def insert_new_findings_rows(status_text: str, rows: Sequence[str]) -> str:
    """Insert `rows` into the `## New findings` table of `_key/build-status.md`.

    Appending blindly to EOF drops rows under `## Auditor` whenever the file
    follows the canonical template. This inserts rows at the foot of the
    existing `## New findings` section, or creates `## New findings` directly
    before `## Next wave` (or `## Auditor`, or EOF) when the section does not
    exist yet.
    """
    if not rows:
        return status_text
    lines = status_text.splitlines()
    new_rows = list(rows)

    section_start = next(
        (i for i, line in enumerate(lines) if line.strip() == "## New findings"),
        None,
    )
    if section_start is not None:
        section_end = next(
            (i for i in range(section_start + 1, len(lines)) if lines[i].startswith("## ")),
            len(lines),
        )
        # Trim trailing blank lines inside the section so rows append directly to the table.
        insert_at = section_end
        while insert_at > section_start + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        updated = lines[:insert_at] + new_rows + lines[insert_at:]
        return "\n".join(updated).rstrip("\n") + "\n"

    # Section does not exist yet: place it before ## Next wave (or ## Auditor), else EOF.
    block_lines = _NEW_FINDINGS_HEADER.splitlines() + new_rows
    anchor = next(
        (
            i
            for i, line in enumerate(lines)
            if line.strip() in ("## Next wave", "## Auditor")
        ),
        None,
    )
    if anchor is not None:
        prefix = lines[:anchor]
        while prefix and not prefix[-1].strip():
            prefix.pop()
        updated = prefix + [""] + block_lines + [""] + lines[anchor:]
    else:
        prefix = list(lines)
        while prefix and not prefix[-1].strip():
            prefix.pop()
        updated = (prefix + [""] if prefix else []) + block_lines
    return "\n".join(updated).rstrip("\n") + "\n"


def update_expected_kdp_carriers(room_conf_path: Path, count: int) -> bool:
    """Update `EXPECTED_KDP_CARRIERS=...` in `room.conf` when its value differs."""
    text = room_conf_path.read_text(encoding="utf-8")
    pattern = re.compile(r'^(EXPECTED_KDP_CARRIERS=)"?(\d+)"?(\s*)$', re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return False
    if int(match.group(2)) == count:
        return False
    updated = pattern.sub(rf"\g<1>{count}\g<3>", text, count=1)
    room_conf_path.write_text(updated, encoding="utf-8")
    return True


@dataclass(frozen=True)
class ConsolidationSummary:
    incoming_files: int
    new_findings: Dict[str, str]
    total_findings: int
    total_labels: int
    carriers_updated_to: Optional[int]


def consolidate_wave(
    room: Path, conf: RoomConf, *, domain_root: Optional[Path] = None
) -> ConsolidationSummary:
    """Consolidate `_key/incoming/*.yaml` into `_key/findings.yaml`,
    `_key/labels.yaml`, `_key/build-status.md`, `room.conf` (if new findings
    change `EXPECTED_KDP_CARRIERS`), and regenerate `_key/findings.md`."""
    key_root = room / conf.get_relative_path("KEY_ROOT")
    findings_path = key_root / "findings.yaml"
    distractors_path = key_root / "distractors.yaml"
    incoming_dir = key_root / "incoming"
    status_path = key_root / "build-status.md"
    labels_path = key_root / "labels.yaml"

    resolved_domain = domain_root if domain_root is not None else domain_root_for_room(conf)
    pack = load_domain(resolved_domain)
    existing = load_findings(findings_path) if findings_path.is_file() else FindingSet([], conf.get("ROOM_CODENAME"))
    declared_prefixes = pack.finding_prefixes()
    conf_prefixes = conf.get("FINDING_PREFIXES").split("|")
    if len(conf_prefixes) == len(pack.workstreams()):
        prefix_for_workstream = derive_prefix_for_workstream(
            pack.workstreams(), conf_prefixes, existing.findings
        )
    elif len(declared_prefixes) == len(pack.sections):
        prefix_for_workstream = declared_prefixes
    else:
        prefix_for_workstream = derive_prefix_for_workstream(
            pack.workstreams(), conf_prefixes, existing.findings
        )
    already_mapped = (
        parse_new_findings_ledger(status_path.read_text(encoding="utf-8"))
        if status_path.is_file()
        else {}
    )

    findings_doc = (
        yaml.safe_load(findings_path.read_text(encoding="utf-8")) or {"findings": []}
        if findings_path.is_file()
        else {"room": conf.get("ROOM_CODENAME"), "findings": []}
    )
    incoming_files = sorted(incoming_dir.glob("*.yaml")) if incoming_dir.is_dir() else []
    incoming_docs = {
        p.stem: (yaml.safe_load(p.read_text(encoding="utf-8")) or {})
        for p in incoming_files
    }

    result = consolidate_wave_incoming(
        findings_doc, incoming_docs, already_mapped, prefix_for_workstream
    )
    findings_path.write_text(
        yaml.safe_dump(result.findings_doc, sort_keys=False), encoding="utf-8"
    )

    labels_doc = (
        (yaml.safe_load(labels_path.read_text(encoding="utf-8")) or {"labels": []})
        if labels_path.is_file()
        else {"labels": []}
    )
    labels_doc = consolidate_wave_labels(labels_doc, incoming_docs)
    labels_path.write_text(yaml.safe_dump(labels_doc, sort_keys=False), encoding="utf-8")

    if result.new_mapping:
        status_text = (
            status_path.read_text(encoding="utf-8")
            if status_path.is_file()
            else f"# Build status — {conf.get('ROOM_CODENAME')}\n"
        )
        rows = [
            f"| {pid} | {fid} | {result.workstream_by_final_id[fid]} |"
            for pid, fid in result.new_mapping.items()
        ]
        status_path.write_text(insert_new_findings_rows(status_text, rows), encoding="utf-8")

    findings = load_findings(findings_path)
    distractors = load_distractors(distractors_path) if distractors_path.is_file() else []
    errors = validate(findings, distractors)
    if errors:
        raise WorkflowError("answer key failed validation after consolidation: " + "; ".join(errors))

    carriers_updated_to: Optional[int] = None
    if result.new_mapping:
        md_carriers = sum(1 for p in findings.all_evidence_paths() if p.endswith(".md"))
        if update_expected_kdp_carriers(room / "room.conf", md_carriers):
            carriers_updated_to = md_carriers

    (key_root / "findings.md").write_text(
        render_findings_md(findings, conf.get("ROOM_CODENAME")), encoding="utf-8"
    )
    return ConsolidationSummary(
        incoming_files=len(incoming_files),
        new_findings=dict(result.new_mapping),
        total_findings=len(findings.findings),
        total_labels=len(labels_doc.get("labels") or []),
        carriers_updated_to=carriers_updated_to,
    )


AUDIT_VERDICT_VALUES = {"reachable": True, "not-reachable": False, "not reachable": False}
AUDIT_VERDICT_FIELDS = ("id", "verdict", "note")


def load_audit_verdicts(path: Path) -> List[Tuple[str, bool, str]]:
    """Read and validate a vdr-auditor verdict file for `record-audit --from-yaml`.

    The note is model-written text derived from the room's documents, so it
    travels in a file and never on a command line. The file must be exactly::

        verdicts:
          - id: ENV-1
            verdict: reachable        # or not-reachable
            note: "Reachable from 11.3.4 + 2.6.2 without the key."

    Parsed with `yaml.safe_load` (no Python tags), and strict: unknown keys,
    YAML booleans or other unrecognised verdicts, non-string or blank ids and
    notes, and a finding listed twice are all refused, so a malformed file can
    never half-record. The note is returned verbatim.
    """
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise WorkflowError(f"{path}: not valid YAML ({exc})") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("verdicts"), list):
        raise WorkflowError(f"{path}: expected a mapping with a 'verdicts' list")
    extra = sorted(str(k) for k in doc if k != "verdicts")
    if extra:
        raise WorkflowError(f"{path}: unknown top-level key(s) {extra}")
    rows = doc["verdicts"]
    if not rows:
        raise WorkflowError(f"{path}: no verdicts listed")
    allowed = ", ".join(sorted(AUDIT_VERDICT_VALUES))
    verdicts: List[Tuple[str, bool, str]] = []
    seen: Set[str] = set()
    for index, row in enumerate(rows, start=1):
        where = f"{path}: verdict {index}"
        if not isinstance(row, dict):
            raise WorkflowError(f"{where} must be a mapping with id, verdict and note")
        unknown = sorted(str(k) for k in row if k not in AUDIT_VERDICT_FIELDS)
        if unknown:
            raise WorkflowError(f"{where}: unknown field(s) {unknown}; only id, verdict and note")
        missing = [k for k in AUDIT_VERDICT_FIELDS if k not in row]
        if missing:
            raise WorkflowError(f"{where}: missing field(s) {missing}")
        fid, verdict, note = row["id"], row["verdict"], row["note"]
        if not isinstance(fid, str) or not fid.strip():
            raise WorkflowError(f"{where}: id must be a non-empty string")
        if not isinstance(verdict, str) or verdict.strip().lower() not in AUDIT_VERDICT_VALUES:
            raise WorkflowError(f"{where} ({fid}): verdict must be one of {allowed}, got {verdict!r}")
        if not isinstance(note, str) or not note.strip():
            raise WorkflowError(f"{where} ({fid}): note must be a non-empty string")
        if fid in seen:
            raise WorkflowError(f"{where}: {fid} is listed more than once")
        seen.add(fid)
        verdicts.append((fid, AUDIT_VERDICT_VALUES[verdict.strip().lower()], note))
    return verdicts


def record_audit_verdicts(
    room: Path,
    conf: RoomConf,
    verdicts: Sequence[Tuple[str, bool, str]],
) -> int:
    """Record `discoverable_from_blind` and `audit_note` into `_key/findings.yaml`,
    validate the registry, and regenerate `_key/findings.md` so the human-readable
    key never stays stale after the audit."""
    if not verdicts:
        raise WorkflowError("no audit verdicts provided")
    key_root = room / conf.get_relative_path("KEY_ROOT")
    findings_path = key_root / "findings.yaml"
    distractors_path = key_root / "distractors.yaml"
    if not findings_path.is_file():
        raise WorkflowError(f"missing {findings_path}")

    doc = yaml.safe_load(findings_path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("findings"), list):
        raise WorkflowError(f"{findings_path}: missing 'findings' list")
    by_id = {row["id"]: row for row in doc["findings"] if isinstance(row, dict) and "id" in row}

    for finding_id, reachable, note in verdicts:
        if finding_id not in by_id:
            raise WorkflowError(f"unknown finding id {finding_id!r} in {findings_path}")
        if not note.strip():
            raise WorkflowError(f"{finding_id}: audit_note must not be empty")
        by_id[finding_id]["discoverable_from_blind"] = bool(reachable)
        by_id[finding_id]["audit_note"] = note.strip()

    findings_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    findings = load_findings(findings_path)
    distractors = load_distractors(distractors_path) if distractors_path.is_file() else []
    errors = validate(findings, distractors)
    if errors:
        raise WorkflowError("answer key failed validation after audit update: " + "; ".join(errors))
    (key_root / "findings.md").write_text(
        render_findings_md(findings, conf.get("ROOM_CODENAME")), encoding="utf-8"
    )
    return len(verdicts)


def check_findings_registry(
    room: Path,
    conf: RoomConf,
    *,
    sync_carriers: bool = False,
    domain_root: Optional[Path] = None,
) -> Tuple[List[str], int]:
    """Validate `_key/findings.yaml` + `_key/distractors.yaml` at Gate B:
    internal consistency, section-subset placement, long-mode house-form
    exclusions, and `EXPECTED_KDP_CARRIERS` parity. When `sync_carriers` is
    True, updates `EXPECTED_KDP_CARRIERS` in `room.conf` to the exact markdown
    evidence carrier count. Regenerates `_key/findings.md` when clean.
    Returns `(errors, md_carrier_count)`."""
    key_root = room / conf.get_relative_path("KEY_ROOT")
    findings = load_findings(key_root / "findings.yaml")
    distractors_path = key_root / "distractors.yaml"
    distractors = load_distractors(distractors_path) if distractors_path.is_file() else []

    errors = list(validate(findings, distractors))
    errors.extend(
        evidence_outside_sections(findings, distractors, conf.get_list("SECTION_DIRS"))
    )

    if doc_length(conf) == "long":
        anchors_path = key_root / "anchors.csv"
        if anchors_path.is_file():
            resolved_domain = domain_root if domain_root is not None else domain_root_for_room(conf)
            pack = load_domain(resolved_domain)
            lengths = load_lengths(resolved_domain, pack)
            hf = house_form_paths(families(read_slot_manifest(anchors_path), lengths))
            hits = sorted(load_bearing_paths(findings, distractors) & hf)
            for path in hits:
                errors.append(
                    f"evidence or distractor placed on house form {path} — move to a derived contract"
                )

    md_carriers = sum(1 for p in findings.all_evidence_paths() if p.endswith(".md"))
    if sync_carriers:
        if not errors:
            update_expected_kdp_carriers(room / "room.conf", md_carriers)
    else:
        declared_carriers = conf.get_int("EXPECTED_KDP_CARRIERS")
        if declared_carriers != md_carriers:
            errors.append(
                f"EXPECTED_KDP_CARRIERS={declared_carriers} in room.conf disagrees with "
                f"findings.yaml ({md_carriers} markdown evidence carrier(s))"
            )

    if not errors:
        (key_root / "findings.md").write_text(
            render_findings_md(findings, conf.get("ROOM_CODENAME")), encoding="utf-8"
        )
    return errors, md_carriers
