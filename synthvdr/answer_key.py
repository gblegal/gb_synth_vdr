"""The classification answer key: _key/labels.yaml -> _key/answer-key.jsonl.

The downstream classifier (gb-docclass) scores itself against rooms whose
generator recorded what every document is, in the classifier's own
vocabulary — its taxonomy's document-type names and its fixed workstream
IDs. That taxonomy is derived in part from the SALI LMSS (MIT, Copyright
(c) 2022 SALI Alliance); the README's licence section says what that means
for this repository and where the full provenance is recorded. Two sources
feed the key:

  - `_key/labels.yaml` — one entry per blind document, written by the
    authoring flow at the moment the document is written (never derived
    afterwards by reading the finished room, which would grade the
    classifier against a second classifier rather than against intent):

        labels:
          - path: "01_corporate/1.1.1_constitutional-01.md"
            document_type: "Articles of association"

  - the domain pack's per-section `classifier_workstream`, which says
    which of the classifier's workstreams a section's documents belong to,
    and `classifier_workstream_by_subsection` where one subsection's
    documents belong to another (Employment's share schemes, which
    gb-docclass reviews as `incentives`).

The output format is pinned by gb-docclass (docs/answer-key-format.md
there): one JSON line per document — source_path, document_type,
primary_workstream, secondary_workstreams, teams_as_of. This side emits
what the generator actually knows: the type it deliberately wrote and the
workstream the room's own organisation assigns. secondary_workstreams is
always empty here — which OTHER teams should see a document is that
project's routing policy, not a fact about the room. teams_as_of names
the gb-docclass document list whose team IDs the row uses (TEAMS_AS_OF
below), so that its scorer reads the row on the teams as they are now and
not as they were before it divided three of them.

The builder refuses a key that covers anything less than the whole blind
tree, in either direction: an unlabelled document would grade the
classifier against silence, and a label pointing at nothing is a typo
that would otherwise sit unnoticed until it mattered. Output is sorted
and carries no timestamp, so the same room produces the same bytes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

import yaml

from .domain import DomainPack
from .roomconf import RoomConf

ANSWER_KEY_NAME = "answer-key.jsonl"
LABELS_NAME = "labels.yaml"
# Where a room keeps the classifier's own document-type list, one name per
# line. It is a COPY of the downstream taxonomy's type names, held in the
# room so the authoring flow can be handed it without reaching into the
# classifier's repository — and so a wave can be checked against it while
# the wave that caused a drift is still the one being worked on.
VOCABULARY_NAME = "classifier-vocab.txt"

# The gb-docclass document list whose team IDs a key is written in, stamped
# on every row as `teams_as_of`. gb-docclass divided three teams on 0.15.0
# (its release 2.0.1, 23 November 2026), and its scorer reads a row with no
# marker on the old map: there a bare `employment` or `finance` is met by
# either half, which would hide a share scheme sent to the wrong team. With
# the marker the row means exactly what it says. Must be three numbers; the
# scorer reads anything else as no marker at all.
TEAMS_AS_OF = "0.15.0"

# gb-docclass's seventeen team IDs on that list (profiles/mna-buyside, the
# `workstreams` of its document list). A copy, like the vocabulary file, so
# a key can be checked without reaching into the classifier's repository.
CLASSIFIER_TEAMS = frozenset(
    {
        "corporate", "commercial", "ip", "it-data", "employment", "incentives",
        "pensions", "real-estate", "finance", "banking", "tax", "litigation",
        "regulatory", "environmental-hs", "esg", "insurance", "operations",
    }
)

# Names gb-docclass no longer issues, with what each became.
RETIRED_TEAMS = {"ip-it": ("ip", "it-data")}

_SHOW = 10


class AnswerKeyError(Exception):
    """The labels file or the domain pack cannot support a complete key."""


def load_vocabulary(path: Path) -> set:
    """The classifier's document-type names, one per line.

    Blank lines and `#` comments are skipped so the file can carry a
    provenance header; everything else is taken verbatim, because a type
    name is matched by exact string equality and normalising it here would
    silently accept a label the classifier itself would not.
    """
    return {
        line.strip()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def labels_outside_vocabulary(labels: Dict[str, str], vocabulary) -> Dict[str, list]:
    """`{document_type: [paths]}` for every label the classifier's list does
    not contain, sorted.

    This exists so a drift can be caught in the WAVE THAT CAUSED IT rather
    than at package time. `answer_key_records` refuses the same condition,
    but it refuses by raising, at the end of the build, once — which is far
    too late to be actionable: the room that surfaced this had 184 of 200
    labels outside the list, written across ten author batches over two
    waves, and every one of them had to be remapped by hand after the fact
    because nothing checked while the authors were still running.

    Returns rather than raises, and groups by type rather than listing
    paths flat, because the caller is a per-wave loop that wants to see
    which NAMES drifted (usually a handful of near-misses — 'NDA' for
    'Non-disclosure agreement') and which documents each one touched.
    """
    out: Dict[str, list] = {}
    for path, document_type in labels.items():
        if document_type not in vocabulary:
            out.setdefault(document_type, []).append(path)
    return {k: sorted(v) for k, v in sorted(out.items())}


def _named(paths) -> str:
    """Up to `_SHOW` paths, naming how many more were cut — the answer-key
    modules' spelling of `qa.runner.truncated`, which they cannot import
    without pulling in every gate."""
    shown = ", ".join(paths[:_SHOW])
    remaining = len(paths) - _SHOW
    if remaining > 0:
        shown += f" (+{remaining} more)"
    return shown


def load_labels(path: Path) -> Dict[str, str]:
    """path -> document_type for every labelled document.

    A duplicate path is refused whether or not the two types agree, for
    the same reason room.conf refuses a key set twice: which copy was
    edited is luck, not intent.
    """
    if not path.is_file():
        raise AnswerKeyError(
            f"no {path.name} at {path} — the authoring flow records each "
            "document's type there as it writes it, and without it there is "
            "nothing to build a key from"
        )
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = doc.get("labels")
    if not isinstance(rows, list):
        raise AnswerKeyError(f"{path}: expected a top-level 'labels:' list")
    labels: Dict[str, str] = {}
    for i, row in enumerate(rows, start=1):
        rel = (row or {}).get("path")
        doc_type = (row or {}).get("document_type")
        if not rel or not doc_type:
            raise AnswerKeyError(
                f"{path}: entry {i} needs both 'path' and 'document_type'"
            )
        if rel in labels:
            raise AnswerKeyError(
                f"{path}: {rel} is labelled twice ({labels[rel]!r} and "
                f"{doc_type!r}) — the later entry would silently win; "
                "remove one"
            )
        labels[rel] = doc_type
    return labels


def consolidate_wave_labels(labels_doc: dict, incoming_docs: Dict[str, dict]) -> dict:
    """Merge a wave's `_key/incoming/*.yaml` label rows into `_key/labels.yaml`'s
    parsed document, and return the merged document.

    Pure and file-I/O-free, with the same two guarantees as
    `schema.consolidate_wave_incoming`, because /vdr-build re-reads every
    prior wave's untouched intake on every wave: an already-applied label
    (same path, same type) is a no-op, and a conflicting one (same path,
    different type) raises naming the file, the path and both claimed
    types — the later value must never silently win, for the same reason
    room.conf refuses a key set twice. Output is sorted by path so the
    canonical file's bytes do not depend on wave order.
    """
    merged: Dict[str, str] = {}
    claimed_by: Dict[str, str] = {}
    for i, row in enumerate(labels_doc.get("labels") or [], start=1):
        rel = (row or {}).get("path")
        doc_type = (row or {}).get("document_type")
        if not rel or not doc_type:
            raise AnswerKeyError(
                f"labels.yaml: entry {i} needs both 'path' and 'document_type'"
            )
        merged[rel] = doc_type
        claimed_by[rel] = "labels.yaml"
    for label, incoming in sorted(incoming_docs.items()):
        for index, row in enumerate((incoming or {}).get("labels") or []):
            rel = (row or {}).get("path")
            doc_type = (row or {}).get("document_type")
            if not rel or not doc_type:
                raise AnswerKeyError(
                    f"{label}: labels[{index}] needs both 'path' and "
                    "'document_type'"
                )
            if rel in merged and merged[rel] != doc_type:
                raise AnswerKeyError(
                    f"{label}: {rel} is already labelled "
                    f"{merged[rel]!r} (by {claimed_by[rel]}) and this row "
                    f"says {doc_type!r} — the later value must not silently "
                    "win; decide which is right and fix the losing file"
                )
            merged[rel] = doc_type
            claimed_by.setdefault(rel, label)
    return {
        "labels": [
            {"path": rel, "document_type": merged[rel]} for rel in sorted(merged)
        ]
    }


def answer_key_records(
    room: Path, conf: RoomConf, pack: DomainPack, vocabulary=None
) -> list:
    """The key's records, in file order, without touching the output file.

    This is the whole derivation — `build_answer_key` writes exactly what
    this returns, and gate 19 rebuilds through this same function to test
    the file on disk for staleness. One implementation, two callers: a
    second derivation would drift from the first, and the gate would then
    certify agreement with itself rather than with the room.

    `vocabulary`, when given, is the classifier's own set of document-type
    names; a label outside it is refused by name. Authors free-type the
    labels, and a drifted name ('NDA' for 'Non-disclosure agreement')
    would otherwise ride into the key and score as a classifier miss.
    Refusals only — it never alters a record — so a rebuild without the
    vocabulary still reproduces a key that was written with one.
    """
    blind_root = room / conf.get_relative_path("BLIND_TREE")
    key_root = room / conf.get_relative_path("KEY_ROOT")
    labels = load_labels(key_root / LABELS_NAME)

    if vocabulary is not None:
        # Same predicate the per-wave check uses, so a wave that clears
        # `labels_outside_vocabulary` cannot fail here for a different reason.
        unknown = sorted(labels_outside_vocabulary(labels, vocabulary))
        if unknown:
            raise AnswerKeyError(
                f"{len(unknown)} label(s) use a name outside the "
                "classifier's document list — likely author drift; fix the "
                "label or extend the list: " + _named(unknown)
            )

    docs = sorted(
        p.relative_to(blind_root).as_posix()
        for p in blind_root.rglob("*")
        if p.is_file() and p.suffix in (".md", ".csv")
    )
    unlabelled = [d for d in docs if d not in labels]
    if unlabelled:
        raise AnswerKeyError(
            f"{len(unlabelled)} blind document(s) have no label — a key "
            "that skips them would grade the classifier against silence: "
            + _named(unlabelled)
        )
    phantom = sorted(set(labels) - set(docs))
    if phantom:
        raise AnswerKeyError(
            f"{len(phantom)} label(s) point at no blind document — a typo "
            "in the path, or a document since removed: " + _named(phantom)
        )

    valid_teams = pack.classifier_teams or CLASSIFIER_TEAMS
    retired_teams = pack.retired_classifier_teams or RETIRED_TEAMS
    teams_as_of = pack.teams_as_of or TEAMS_AS_OF

    records = []
    for rel in docs:
        parts = rel.split("/")
        section_dir = parts[0]
        section = pack.section_by_dir(section_dir)
        if not section.classifier_workstream:
            raise AnswerKeyError(
                f"section {section_dir} has no classifier_workstream in "
                "the domain pack's sections.yaml — add the field before "
                "building a key from this pack"
            )
        # A document directly under its section has no subsection folder.
        subsection_dir = parts[1] if len(parts) > 2 else ""
        team = section.classifier_workstream_for(subsection_dir)
        _check_team(team, section_dir, valid_teams, retired_teams, teams_as_of)
        records.append(
            {
                "source_path": rel,
                "document_type": labels[rel],
                "primary_workstream": team,
                "secondary_workstreams": [],
                "teams_as_of": teams_as_of,
            }
        )
    return records


def _check_team(
    team: str,
    section_dir: str,
    valid_teams=CLASSIFIER_TEAMS,
    retired_teams=RETIRED_TEAMS,
    teams_as_of: str = TEAMS_AS_OF,
) -> None:
    """Refuse a team the domain pack's classifier team list does not issue,
    naming the section, so a stale or misspelt ID in sections.yaml never
    reaches a key."""
    if team in valid_teams:
        return
    if team in retired_teams:
        raise AnswerKeyError(
            f"section {section_dir} names {team!r}, which gb-docclass retired "
            f"on document list {teams_as_of}; it became "
            f"{' and '.join(retired_teams[team])} — name the one this "
            "section's documents belong to in sections.yaml"
        )
    raise AnswerKeyError(
        f"section {section_dir} names {team!r}, which is not one of "
        f"the classifier teams on document list {teams_as_of}: "
        + ", ".join(sorted(valid_teams))
    )


def build_answer_key(
    room: Path, conf: RoomConf, pack: DomainPack, vocabulary=None
) -> Path:
    """Write _key/answer-key.jsonl covering every blind document."""
    records = answer_key_records(room, conf, pack, vocabulary=vocabulary)
    out = room / conf.get_relative_path("KEY_ROOT") / ANSWER_KEY_NAME
    out.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    return out
