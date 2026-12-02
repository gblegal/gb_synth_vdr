"""Two-tier depth lint.

This gate catches accidental thinness (nobody finished writing the
document) and residual template artifacts (a placeholder marker left
behind). It does NOT catch deliberate padding: repeated boilerplate, YAML
front matter, fenced code blocks and long cross-reference lists all
inflate wordcount() and all pass. It is a floor beneath which a document
cannot credibly be finished — not a quality signal above that floor, and
not a general anti-padding guarantee.

METRIC CAVEATS, which any band quoted against wordcount() must state:
  1. Markdown table pipes tokenise as words, so table-heavy documents read
     15-25% longer than their prose.
  2. CJK characters are counted at half weight, not as a single token, so
     Japanese and Chinese documents are not systematically under-counted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from ..domain import DomainPack
from ..lengths import Lengths
from ..roomconf import doc_length
from ..text import (
    PLACEHOLDER_TOKENS,
    PREAMBLE,
    _CJK,
    part_counts,
    placeholder_hit as _placeholder_hit,
    strip_annotation,
    wordcount,
)
from .runner import fail, ok, skip, truncated

__all__ = [
    "DepthLintError",
    "PLACEHOLDER_TOKENS",
    "PREAMBLE",
    "_CJK",
    "_placeholder_hit",
    "classify_archetype",
    "depth_problems",
    "floor_for",
    "gate_10_depth",
    "part_counts",
    "slot_floor",
    "strip_annotation",
    "wordcount",
]


class DepthLintError(Exception):
    """A slot's tier in anchors.csv is not a recognised tier ('A' or 'F')."""


def classify_archetype(filename: str, pack: DomainPack) -> str:
    lowered = filename.lower()
    best = None  # (pattern_length, floor, name)
    for name, archetype in pack.archetypes.items():
        for pattern in archetype.filename_patterns:
            if pattern in lowered:
                # Longest matching pattern wins ("trust-deed" beats "deed").
                # On an equal-length tie across two archetypes, the HIGHER
                # floor wins — the safe direction, and one that does not
                # depend on which archetype happens to be declared first in
                # archetypes.yaml (an alphabetise-the-file edit must never
                # silently change a real document's floor).
                candidate = (len(pattern), archetype.floor, name)
                if best is None or candidate[:2] > best[:2]:
                    best = candidate
    return best[2] if best else pack.default_archetype


def _require_tier(slot_id: str, tier: str) -> None:
    if tier not in ("A", "F"):
        raise DepthLintError(f"{slot_id}: invalid tier {tier!r} in anchors.csv, expected 'A' or 'F'")


def floor_for(slot_id: str, filename: str, tier: str, pack: DomainPack) -> int:
    _require_tier(slot_id, tier)
    if tier == "F":
        return pack.tier_f_floor
    return pack.archetypes[classify_archetype(filename, pack)].floor


def slot_floor(
    slot_id: str, rel_path: str, tier: str, pack: DomainPack, lengths: Optional[Lengths] = None
) -> int:
    """The depth floor for one slot, in either length mode.

    Short mode (`lengths is None`) is `floor_for`, untouched — kept as its own
    function with its own signature so every short-mode caller is untouched too.
    Long mode holds an agreement-bearing slot to its band's floor whatever its
    tier (spec §5: every agreement slot goes long), and every other slot to
    exactly what short mode would.
    """
    if lengths is not None:
        row = lengths.row_for_rel_path(rel_path)
        if row is not None:
            _require_tier(slot_id, tier)
            return lengths.bands[row.band].floor
    return floor_for(slot_id, Path(rel_path).name, tier, pack)


def depth_problems(
    paths: Iterable[Path],
    tiers: Dict[str, str],
    pack: DomainPack,
    flag_string: str,
    lengths: Optional[Lengths] = None,
    reader: Optional[Callable[[Path], str]] = None,
    wordcounter: Optional[Callable[[Path, str], int]] = None,
) -> List[str]:
    """What gate 10 would say about `paths`, as a list of problem strings.

    Split out of `gate_10_depth` so `/vdr-build` can run the same check over
    one wave's output, straight after the authors return and before anything
    is consolidated. It needs to, because a `vdr-author` subagent cannot: its
    frontmatter grants `Read, Write, Edit, Grep, Glob` and no Bash, so it has
    no way to run `wordcount()` and every depth figure it reports is a visual
    estimate. In the build that surfaced this, every estimate was HIGH — ~1,450
    for 1,190 against a 1,200 floor, ~3,050 for 2,447 against 2,500 — and seven
    of 40 documents landed under floor, costing a whole remediation wave.

    Sharing this function rather than putting the loop in the skill's own
    fenced example is the point: a reimplementation there would be free to
    drift from the gate it is meant to predict, which is how a wave could pass
    its own check and fail gate 10 anyway.

    `tiers` is `read_anchors_csv`'s mapping. `flag_string` is `FLAG_STRING_1`:
    an annotation block is stripped before counting, so a flagged twin passed
    here is held to the floor its blind twin must clear. `lengths` is
    `load_lengths(...)` in a long room and None in a short one; see `slot_floor`.
    """
    read = reader or (lambda p: p.read_text(encoding="utf-8"))
    problems: List[str] = []
    for path in paths:
        slot_id = path.stem.split("_", 1)[0]
        tier = tiers.get(slot_id)
        if tier is None:
            problems.append(f"{slot_id}: absent from anchors.csv")
            continue
        try:
            floor = slot_floor(slot_id, "/".join(path.parts[-3:]), tier, pack, lengths)
        except DepthLintError as exc:
            problems.append(str(exc))
            continue
        text = strip_annotation(read(path), flag_string)
        hit = _placeholder_hit(text)
        if hit:
            problems.append(f"{slot_id}: placeholder token {hit!r}")
            continue
        count = wordcounter(path, flag_string) if wordcounter is not None else wordcount(text)
        if count < floor:
            problems.append(f"{slot_id}: {count} words, floor {floor} (tier {tier})")
    return problems


def gate_10_depth(ctx):
    tiers = ctx.anchors_tiers()
    if tiers is None:
        return skip("10", "depth lint", "_key/anchors.csv absent")
    files = [p for p in ctx.blind_files() if p.suffix == ".md"]
    if not files:
        return skip("10", "depth lint", f"{ctx.blind_root} absent or empty")

    pack = ctx.domain()
    long_mode = doc_length(ctx.conf) == "long"
    problems = depth_problems(
        files,
        tiers,
        pack,
        ctx.conf.get("FLAG_STRING_1"),
        ctx.lengths() if long_mode else None,
        reader=ctx.read_text,
        wordcounter=ctx.doc_wordcount,
    )

    metric_note = "(metric: whitespace tokens, table pipes counted, CJK at half weight)"
    if long_mode:
        metric_note += " (DOC_LENGTH long: agreement slots held to their band floors)"
    if problems:
        return fail("10", "depth lint", truncated(problems) + " " + metric_note)
    return ok("10", "depth lint", f"{len(files)} documents above their floors {metric_note}")
