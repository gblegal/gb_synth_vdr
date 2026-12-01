"""Gate 22: house forms are benign, have blanks, and are genuinely derived from.

Long rooms only. A short room — or a long one in which no target-paper
subfolder has three slots — PASSes with the reason, following gate 19: under
--strict a SKIP is a failure, and a gate about an artefact a room does not have
must not fail it. Spec §10.4.
"""

from __future__ import annotations

from ..houseforms import blanks, derivation_problems, families, house_form_paths
from ..roomconf import doc_length
from ..schema import load_bearing_paths
from .runner import fail, ok, skip, truncated

NAME = "house forms"


def gate_22_house_forms(ctx):
    if doc_length(ctx.conf) != "long":
        return ok("22", NAME, "not applicable — DOC_LENGTH is short")
    slots = ctx.anchors_slots()
    if slots is None:
        return skip("22", NAME, "_key/anchors.csv absent")
    lengths = ctx.lengths()
    fams = families(slots, lengths)
    if not fams:
        return ok("22", NAME, "not applicable — no target-paper subfolder in this room has three or more slots")

    problems = [
        f"{path}: answer-key evidence on a house form"
        for path in sorted(load_bearing_paths(ctx.findings, ctx.distractors) & house_form_paths(fams))
    ]
    houses_checked = 0
    derived_checked = 0
    for family in fams:
        house_path = ctx.blind_root / family.house_form.rel_path
        present_derived = [
            slot for slot in family.derived if (ctx.blind_root / slot.rel_path).is_file()
        ]
        if not house_path.is_file():
            if present_derived:
                names = ", ".join(s.slot_id for s in present_derived)
                problems.append(
                    f"{family.house_form.slot_id}: house form missing while derived slot(s) exist ({names})"
                )
            continue
        houses_checked += 1
        house_text = ctx.read_text(house_path)
        if not blanks(house_text):
            problems.append(f"{family.house_form.slot_id}: house form has no bracketed blanks")
        for slot in present_derived:
            derived_checked += 1
            derived_text = ctx.read_text(ctx.blind_root / slot.rel_path)
            for problem in derivation_problems(house_text, derived_text):
                problems.append(f"{slot.slot_id}: {problem}")
    if problems:
        return fail("22", NAME, truncated(problems))
    if houses_checked == 0:
        return skip("22", NAME, f"no house form documents present under {ctx.conf.get('BLIND_TREE')}")
    return ok("22", NAME, f"{len(fams)} families, {derived_checked} derived contract(s) checked")
