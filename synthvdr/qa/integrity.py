"""Integrity gates: subset reconciliation, fact-sheet reconciliation, discoverability,
answer-key validation, and the eval room's classification key."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Set

from ..answer_key import (
    ANSWER_KEY_NAME,
    VOCABULARY_NAME,
    AnswerKeyError,
    answer_key_records,
    load_vocabulary,
)
from ..domain import DomainError
from ..namecheck import section_rows
from ..roomconf import RoomConfError
from ..schema import validate as validate_answer_key
from ..subset import check_subset
from .runner import fail, ok, skip, truncated


def gate_11_subset(ctx):
    subset_dir = ctx.room / "subset"
    if not subset_dir.is_dir():
        return skip("11", "subset reconciliation", "subset/ not built")
    report = check_subset(ctx.findings, subset_dir, ctx.distractors)
    if not report.complete:
        return fail("11", "subset reconciliation", truncated(report.errors))
    return ok(
        "11",
        "subset reconciliation",
        f"{report.total} documents, {report.findings_covered}/{report.findings_total} findings covered",
    )


@dataclass(frozen=True)
class CanonicalFigure:
    key: str
    value: str
    superseded: List[str] = field(default_factory=list)


def _is_dash_char(ch: str) -> bool:
    """True for any dash-like character, checked as a property, not a list.

    Unicode category "Pd" (Dash Punctuation) already covers HYPHEN-MINUS,
    HYPHEN, NON-BREAKING HYPHEN, FIGURE DASH, EN DASH, EM DASH and the rest
    of that family in one test. U+2212 MINUS SIGN is the one dash-shaped
    character Unicode puts outside "Pd" — it is category "Sm" (Symbol,
    math) — so it is named explicitly rather than folded into the
    category check.
    """
    return unicodedata.category(ch) == "Pd" or ch == "\u2212"


def _cell_has_no_superseded_values(cell: str) -> bool:
    """True for any cell that carries no real superseded value.

    This is a property of the cell's content, not a fixed list of accepted
    sentinel strings: the target set (any dash-like character, any count,
    any mix, plus whitespace) is open-ended, while the false-positive set
    is empty — no legitimate figure value is made up solely of dashes and
    whitespace. A single ASCII "-" must mean "none" exactly as much as a
    NON-BREAKING HYPHEN or FIGURE DASH does; a literal list of accepted
    dash characters would always be one character behind whatever a fact
    sheet's editing tool happens to autocorrect punctuation into. A
    genuine negative figure like "-5m" is not dash-only — "5m" is neither
    a dash nor whitespace — and correctly survives as a real value.
    """
    return all(_is_dash_char(ch) or ch.isspace() for ch in cell)


_CANONICAL_HEADING = "## canonical figures"


def _is_figure_row(cells: List[str]) -> bool:
    """False for a table's header ("Key") and separator rows."""
    return cells[0].lower() != "key" and not set(cells[0]) <= {"-", ":"}


def parse_canonical_figures(fact_sheet_text: str) -> List[CanonicalFigure]:
    """Every canonical figure declared under EVERY `## Canonical figures` heading
    in the fact sheet, not just the first — see `namecheck.section_rows`."""
    figures: List[CanonicalFigure] = []
    for cells in section_rows(fact_sheet_text, _CANONICAL_HEADING):
        if len(cells) < 3 or not _is_figure_row(cells):
            continue
        superseded = [] if _cell_has_no_superseded_values(cells[2]) else [
            s.strip() for s in cells[2].split(";") if s.strip()
        ]
        figures.append(CanonicalFigure(key=cells[0], value=cells[1], superseded=superseded))
    return figures


def _has_canonical_figures_heading(fact_sheet_text: str) -> bool:
    return any(
        line.strip().lower().startswith(_CANONICAL_HEADING)
        for line in fact_sheet_text.splitlines()
    )


def _diagnose_malformed_table(fact_sheet_text: str) -> str:
    """Explain why the '## Canonical figures' table produced no figures.

    Distinguishes the shapes an author is actually likely to hit, rather
    than guessing "missing column" for every empty-figures result: that
    diagnosis is right for a 2-column header, but wrong — and misleading —
    for a well-formed 3-column header that simply has no data rows under
    it yet, or for a heading with no table beneath it at all. It reads the
    same rows `parse_canonical_figures` does, every table in the file, so a
    diagnosis is never made against a truncated prefix of the fact sheet.
    """
    rows = list(section_rows(fact_sheet_text, _CANONICAL_HEADING))
    if not rows:
        return "'## Canonical figures' heading found but no table rows beneath it"

    header = rows[0]
    if len(header) < 3:
        return (
            "'## Canonical figures' table present but malformed — its header row "
            "has fewer than 3 columns (Key | Value | Superseded); check for a "
            "missing column"
        )

    if not any(_is_figure_row(r) for r in rows):
        return (
            "'## Canonical figures' table present with a valid 3-column header but "
            "no data rows beneath it"
        )

    return "'## Canonical figures' table present but malformed"


def _would_extend_a_token(ch) -> bool:
    """True iff `ch` sitting next to a match would extend it into a longer
    number or word — the only thing `_isolated_contains` exists to detect.

    Deliberately `isdecimal() or isalpha()`, not `isalnum()`. `isalnum()`
    is Unicode-wide and also true for category "No" (Number, other), which
    includes superscript and subscript digits such as footnote markers
    ("²", "¹") — those are annotations glued onto a figure, not digits
    extending it, and must not disqualify a match. `isdecimal()` still
    catches genuine embedding by a non-ASCII decimal digit (full-width
    "０", Arabic-Indic "٣"), and `isalpha()` still catches embedding inside
    a word — between them they express the actual invariant, no broader
    and no narrower: a figure must not sit inside a longer number or word.
    """
    return ch is not None and (ch.isdecimal() or ch.isalpha())


def _isolated_contains(needle: str, haystack: str) -> bool:
    """True if `needle` occurs in `haystack` at a real word boundary.

    Deliberately not a `\b`-word-boundary regex: `\b` fires between a
    non-word and a word character, but a currency symbol like "£" is
    itself non-word, so "\b£64.0m" never matches right after a space —
    neither side of that boundary is a word character, so every
    currency-prefixed figure would silently stop matching. This checks the
    actual neighbouring character instead, via `_would_extend_a_token`: a
    match is rejected only when the character immediately before or after
    it would extend it into a longer number or word, which is exactly the
    case that makes "700m" a false hit inside "GBP 3700m" or "25m" a false
    miss inside "1725m" (the digit '7' butts right up against it), while
    still accepting a figure that starts or ends with punctuation — or a
    footnote marker like "GBP 725m¹" — or sits at the very start or end of
    the text.
    """
    if not needle:
        return False
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx == -1:
            return False
        before = haystack[idx - 1] if idx > 0 else None
        after_idx = idx + len(needle)
        after = haystack[after_idx] if after_idx < len(haystack) else None
        if not _would_extend_a_token(before) and not _would_extend_a_token(after):
            return True
        start = idx + 1


_WORD_RUN = re.compile(r"[^\W_]+")


def _runs(text: str) -> Set[str]:
    """Every maximal run of characters `_would_extend_a_token` holds together.

    An isolated occurrence of a figure lines up with whole runs of the text
    it sits in: each run inside the figure ends at the figure's own
    punctuation, or at a neighbour `_isolated_contains` has already required
    not to extend it. So every run of a figure is a run of any document that
    holds it, and a document lacking one of them cannot hold it — which is
    what lets gate 13 search only the documents that might.

    Every Unicode code point with `isdecimal() or isalpha()` lies in `[^\\W_]`,
    so extracting unique `[^\\W_]+` spans in C and splitting only the rare
    non-ASCII tokens containing non-decimal numeric characters (such as
    footnote superscripts "¹", "²") yields the exact same token set without
    allocating a translated copy of the whole document.
    """
    out: Set[str] = set()
    for token in set(_WORD_RUN.findall(text)):
        if token.isascii():
            out.add(token)
            continue
        buf: List[str] = []
        for ch in token:
            if ch.isdecimal() or ch.isalpha():
                buf.append(ch)
            elif buf:
                out.add("".join(buf))
                buf.clear()
        if buf:
            out.add("".join(buf))
    return out


def _room_search(texts: List[str]):
    """`_isolated_contains` over every text at once, answered from an index.

    Searching the texts one by one is the same test as searching them
    joined: a figure comes from one table row and so holds no line break,
    which is the only thing that could span two documents. The index sends
    each figure to the documents holding its rarest run, rather than through
    the whole room, which scaled with figures times room size and was most
    of the QA run's time on a 2,000-document room.
    """
    runs_of = [_runs(text) for text in texts]
    holders: Dict[str, List[int]] = {}
    for number, runs in enumerate(runs_of):
        for run in runs:
            holders.setdefault(run, []).append(number)

    def search(value: str) -> bool:
        runs = _runs(value)
        if runs:
            rarest = min(runs, key=lambda run: len(holders.get(run, ())))
            candidates = [n for n in holders.get(rarest, ()) if runs <= runs_of[n]]
        else:
            candidates = range(len(texts))
        return any(_isolated_contains(value, texts[number]) for number in candidates)

    return search


def gate_13_fact_sheet(ctx):
    """Canonical figures must appear in the room; superseded ones must not survive.

    Presence is checked with `_isolated_contains`, not plain substring `in`:
    a canonical or superseded value must occur at a real word boundary, not
    merely as a run of characters embedded inside a longer token. Without
    that, "700m" would be found "surviving" inside "GBP 3700m" (false FAIL)
    and "25m" would be found "present" inside "1725m" (false PASS — the
    worse direction, since this is the anti-thin-filler gate).

    A superseded value that is itself a substring of its own figure's
    canonical value at a real word boundary (e.g. canonical "31 March
    2026", superseded "March 2026") can never pass even the isolated check:
    the canonical value's own required presence in the room always carries
    that occurrence of the superseded value with it. That is a
    self-contradiction in the fact sheet, not a defect in the room, and no
    room edit could ever satisfy it — so it is detected and reported
    separately, naming the fact sheet as the thing to fix, rather than
    surfacing as an unfixable "superseded value still present". This check
    stays scoped to the same figure; a value that merely happens to overlap
    a *different* figure's canonical value is not this defect (see
    `_isolated_contains` above, which already stops "700m" from being
    falsely read inside "3700m" belonging to another figure entirely).
    """
    fact_sheet = ctx.key_root / "fact-sheet.md"
    if not fact_sheet.is_file():
        return skip("13", "fact-sheet reconciliation", "_key/fact-sheet.md absent")
    files = [p for p in ctx.blind_files() if p.suffix in (".md", ".csv")]
    if not files:
        return skip("13", "fact-sheet reconciliation", f"{ctx.blind_root} absent or empty")
    text = fact_sheet.read_text(encoding="utf-8")
    figures = parse_canonical_figures(text)
    if not figures:
        if _has_canonical_figures_heading(text):
            return skip("13", "fact-sheet reconciliation", _diagnose_malformed_table(text))
        return skip("13", "fact-sheet reconciliation", "no '## Canonical figures' table in fact sheet")
    in_room = _room_search([ctx.read_text_lossy(p)[0] for p in files])
    problems = []
    missing_mid_build = []
    mid_build = getattr(ctx, "mid_build", False)
    for figure in figures:
        if not in_room(figure.value):
            if mid_build:
                missing_mid_build.append(figure.key)
            else:
                problems.append(f"{figure.key}: canonical value {figure.value!r} appears nowhere")
        for old in figure.superseded:
            if _isolated_contains(old, figure.value):
                problems.append(
                    f"{figure.key}: superseded value {old!r} is a substring of its own "
                    f"canonical value {figure.value!r} — the fact sheet is self-contradictory "
                    "(this can never pass), fix the fact sheet, not the room"
                )
                continue
            if in_room(old):
                problems.append(f"{figure.key}: superseded value {old!r} still present")
    if problems:
        return fail("13", "fact-sheet reconciliation", truncated(problems))
    if missing_mid_build:
        return ok(
            "13",
            "fact-sheet reconciliation",
            f"mid-build: {len(figures) - len(missing_mid_build)}/{len(figures)} canonical figures "
            "authored; 0 superseded values surviving",
        )
    return ok("13", "fact-sheet reconciliation", f"{len(figures)} canonical figures reconciled")


def gate_15_discoverability(ctx):
    """A finding nobody can reach from the blind room is a corpus bug no grep detects.

    `discoverable_from_blind` is a tri-state, and the distinction matters:
    False means an auditor tried and could not reach the finding from the
    blind room; None means no one has audited it yet. Both are gate
    failures, but they are different failures with different fixes, so
    both are named when both are present — reporting only the first
    category and hiding the second would cost the author a second gate run
    to learn something the gate already knew on the first pass. An
    unaudited finding is not, by default, presumed reachable.

    The audit flags are read from the answer key, but the conclusion this
    gate reports is about the BLIND TREE — so it must not state that
    conclusion when there is no blind tree to state it about. Without the
    guard below, a room whose documents were never authored drew a
    confident "N findings reachable from the blind room" while every other
    blind-tree gate SKIPped beside it: a count reported against no oracle,
    which is this project's worst defect class. The flags in that state
    describe a tree that no longer exists, or never did.
    """
    findings = ctx.findings.findings
    if not findings:
        return skip("15", "discoverability audit", "no findings in the answer key")
    if not [p for p in ctx.blind_files() if p.suffix in (".md", ".csv")]:
        return skip("15", "discoverability audit", f"{ctx.blind_root} absent or empty")
    unreachable = [f.id for f in findings if f.discoverable_from_blind is False]
    unaudited = [f.id for f in findings if f.discoverable_from_blind is None]
    invalid = [
        f"{f.id} ({f.discoverable_from_blind!r})"
        for f in findings
        if not (f.discoverable_from_blind is None or isinstance(f.discoverable_from_blind, bool))
    ]
    if getattr(ctx, "mid_build", False) and not unreachable and not invalid and unaudited:
        return skip(
            "15",
            "discoverability audit",
            f"mid-build: {len(unaudited)} finding(s) await post-build vdr-auditor",
        )
    if unreachable or unaudited or invalid:
        parts = []
        if invalid:
            parts.append(
                f"non-boolean discoverable_from_blind: {truncated(invalid, sep=', ')} — "
                "must be YAML boolean true/false or null, not a string"
            )
        if unreachable:
            parts.append(f"not reachable from the blind room: {truncated(unreachable, sep=', ')}")
        if unaudited:
            parts.append(
                f"not audited: {truncated(unaudited, sep=', ')} — run the vdr-auditor subagent"
            )
        return fail("15", "discoverability audit", "; ".join(parts))
    return ok("15", "discoverability audit", f"{len(findings)} findings reachable from the blind room")


def gate_17_answer_key_validation(ctx):
    """`synthvdr.schema.validate()` — the answer key's own internal-consistency
    check — wired into the gate suite so a malformed key can never reach
    `/vdr-package` silently.

    Before this gate existed, `validate()` was called nowhere in `synthvdr/`
    at all: it appeared only as a manual step documented in the
    `/vdr-findings` skill. `load_findings`/`load_distractors` only check
    required fields, types and severities — they never ran a dangling
    `cross_links` entry, a `multi_document`/`corroboration` mismatch, a
    corroboration path that re-lists its own source, or a distractor whose
    `location`/`resolution` doubles as real evidence for a finding, through
    `validate()`'s own checks. A findings/distractors document with any of
    those defects could load cleanly, pass every one of the other sixteen
    gates, pass `/vdr-qa --strict` and pass `/vdr-package --strict`, and
    ship with a silently broken answer key — precisely the failure class
    this project's SKIP discipline exists to rule out, just for a check
    nobody had ever wired to a gate. Made a gate, rather than called
    directly from `/vdr-qa`'s or `/vdr-package`'s CLI, so it inherits SKIP
    discipline and `--strict` the same way every other answer-key check in
    this module already does, instead of being a second, differently-gated
    mechanism.

    SKIPs only when there is nothing at all to validate (no findings and no
    distractors loaded) — the same convention gate 15 uses for an absent
    findings file. `validate()`'s own return value is a list of
    human-readable problem strings; they are passed straight through to
    `detail`, never summarised down to "the answer key is invalid", so a
    FAIL names the specific defect(s) the way every other gate here does.
    """
    if not ctx.findings.findings and not ctx.distractors:
        return skip("17", "answer-key validation", "no findings or distractors to validate")
    problems = validate_answer_key(ctx.findings, ctx.distractors)
    if problems:
        return fail("17", "answer-key validation", truncated(problems))
    return ok(
        "17",
        "answer-key validation",
        f"{len(ctx.findings.findings)} finding(s), {len(ctx.distractors)} distractor(s) internally consistent",
    )


def gate_19_eval_answer_key(ctx):
    """An eval room does not freeze without a complete, current
    classification answer key.

    `python3 -m synthvdr answerkey` refuses to WRITE a partial key, but
    until this gate nothing required an eval room to HAVE one: a room
    could declare ROOM_ROLE="eval", pass every other gate and
    `/vdr-package --strict`, and ship unusable for the one thing an eval
    room exists to do — score the classifier. And a key written early
    could go quietly stale as later waves added or relabelled documents,
    because the file records what the room looked like when the command
    last ran, not what it looks like now.

    So for an eval room this gate rebuilds the key in memory through
    `answer_key_records` — the same derivation the CLI writes, one
    implementation with two callers, so the gate certifies agreement with
    the room rather than with a second derivation that could drift — and
    compares it row by row with the file on disk. A missing file, a
    malformed line, a document the key does not cover, a key line whose
    document is gone, or a row that no longer matches the labels all FAIL
    by name, and every failure names the re-run that fixes it.

    An exemplar room PASSes with a detail saying why: it teaches the
    classifier and is never scored against, so the key is an artefact it
    is right not to have. Not SKIP — under --strict a skip is a hard
    failure, and every exemplar room ever packaged would fail a gate
    about an artefact that does not apply to it. A room with no
    ROOM_ROLE at all SKIPs, deferring to gate 18's FAIL: until the room
    says which side of the split it is on, whether a key is required
    cannot be decided — and --strict still refuses the room.
    """
    try:
        role = ctx.conf.get("ROOM_ROLE")
    except RoomConfError:
        return skip(
            "19",
            "eval answer key",
            "room.conf has no ROOM_ROLE — gate 18 fails that first; until "
            "the room declares its side of the exemplar/eval split, "
            "whether a classification key is required cannot be decided",
        )
    if role != "eval":
        return ok(
            "19",
            "eval answer key",
            "exemplar room — it teaches the classifier and is never scored "
            "against, so no classification key is required",
        )

    key_path = ctx.key_root / ANSWER_KEY_NAME
    if not key_path.is_file():
        if getattr(ctx, "mid_build", False):
            return skip(
                "19",
                "eval answer key",
                "mid-build: answer-key.jsonl is built at /vdr-package",
            )
        return fail(
            "19",
            "eval answer key",
            f"an eval room exists to score the classifier, and this one "
            f"has no {ANSWER_KEY_NAME} under {ctx.conf.get('KEY_ROOT')} — "
            "run python3 -m synthvdr answerkey (with --vocabulary) before "
            "packaging",
        )

    try:
        vocab_path = ctx.key_root / VOCABULARY_NAME
        vocabulary = load_vocabulary(vocab_path) if vocab_path.is_file() else None
        expected = answer_key_records(
            ctx.room, ctx.conf, ctx.domain(), vocabulary=vocabulary
        )
    except (AnswerKeyError, DomainError) as exc:
        return fail(
            "19",
            "eval answer key",
            f"the key on disk cannot be checked against a fresh rebuild: "
            f"{exc}",
        )

    actual = []
    for n, line in enumerate(
        key_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            actual.append(json.loads(line))
        except json.JSONDecodeError:
            return fail(
                "19",
                "eval answer key",
                f"{ANSWER_KEY_NAME} line {n} is not valid JSON — rewrite "
                "the key with python3 -m synthvdr answerkey",
            )

    if actual != expected:
        expected_by_path = {r["source_path"]: r for r in expected}
        actual_by_path = {r.get("source_path"): r for r in actual}
        missing = sorted(set(expected_by_path) - set(actual_by_path))
        extra = sorted(set(actual_by_path) - set(expected_by_path))
        changed = sorted(
            p
            for p in set(expected_by_path) & set(actual_by_path)
            if expected_by_path[p] != actual_by_path[p]
        )
        parts = []
        if missing:
            parts.append(
                f"{len(missing)} document(s) the key does not cover: "
                + truncated(missing)
            )
        if extra:
            parts.append(
                f"{len(extra)} key line(s) with no blind document: "
                + truncated(extra)
            )
        if changed:
            parts.append(
                f"{len(changed)} row(s) that no longer match the labels: "
                + truncated(changed)
            )
        if not parts:
            # Same rows both sides, different order — the deterministic
            # sort is broken, which no per-path diff can name.
            parts.append(
                "the rows are out of order against the deterministic rebuild"
            )
        return fail(
            "19",
            "eval answer key",
            "the key on disk is stale (" + "; ".join(parts) + ") — re-run "
            "python3 -m synthvdr answerkey",
        )

    return ok(
        "19",
        "eval answer key",
        f"{len(expected)} document(s) keyed; the file matches a fresh "
        "rebuild",
    )
