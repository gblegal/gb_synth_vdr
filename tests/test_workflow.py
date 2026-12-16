"""Tests for synthvdr.workflow, boundary-aware batching, derived-contract
weighting, workflow CLI subcommands, and `synthvdr.qa --mid-build`."""

from __future__ import annotations

import textwrap

import pytest
import yaml

from synthvdr.__main__ import main
from synthvdr.domain import DEFAULT_DOMAIN_ROOT, load_domain
from synthvdr.lengths import DERIVED_CONTRACT_FACTOR, SHORT_DOC_WEIGHT, load_lengths
from synthvdr.qa.__main__ import main as qa_main
from synthvdr.roomconf import load_room_conf
from synthvdr.schema import load_findings
from synthvdr.slots import SIZE_PRESETS, Slot, batch_by_budget, batch_by_count, build_slot_manifest, write_anchors_csv
from synthvdr.workflow import (
    insert_new_findings_rows,
    select_wave,
)
from tests.conftest import room_conf_text


def _slot(idx: int, tier: str = "F") -> Slot:
    return Slot(
        slot_id=f"1.1.{idx}",
        section_dir="01_corporate",
        subsection="1.1_constitutional",
        slug=f"1.1.{idx}_constitutional-{idx:02d}",
        tier=tier,
    )


# --- boundary-aware batching & derived-contract weights ----------------------


def test_batch_by_budget_never_straddles_group_boundaries():
    """Benign house forms and filler must never share a batch with load-bearing
    slots (which would silently upgrade those benign slots to Opus)."""
    slots = [_slot(1), _slot(2), _slot(3), _slot(4)]
    weights = {s.rel_path: 1000 for s in slots}
    groups = {
        slots[0].rel_path: "house_form",
        slots[1].rel_path: "load_bearing",
        slots[2].rel_path: "filler",
        slots[3].rel_path: "filler",
    }
    batches = batch_by_budget(
        slots, weights, budget=10_000, max_batches=5, group_of=lambda s: groups[s.rel_path]
    )
    assert [[s.slot_id for s in b] for b in batches] == [
        ["1.1.1"],
        ["1.1.2"],
        ["1.1.3", "1.1.4"],
    ]


def test_batch_by_count_splits_load_bearing_from_filler():
    slots = [_slot(i) for i in range(1, 6)]
    lb = {slots[0].rel_path, slots[1].rel_path}
    batches = batch_by_count(
        slots, max_per_batch=10, max_batches=5, group_of=lambda s: s.rel_path in lb
    )
    assert [[s.slot_id for s in b] for b in batches] == [
        ["1.1.1", "1.1.2"],
        ["1.1.3", "1.1.4", "1.1.5"],
    ]


def test_derived_contracts_are_discounted_in_weight_for():
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    lengths = load_lengths(DEFAULT_DOMAIN_ROOT, pack)
    agreement = "05_commercial/5.1_customer-contracts/5.1.2_customer-contracts-02.md"
    full = lengths.weight_for(agreement)
    derived = lengths.weight_for(agreement, derived=True)
    assert derived == round(full * DERIVED_CONTRACT_FACTOR)
    assert derived < full

    # Short agreements stay floored at SHORT_DOC_WEIGHT.
    nda = "05_commercial/5.5_ndas/5.5.2_ndas-02.md"
    assert lengths.weight_for(nda, derived=True) >= SHORT_DOC_WEIGHT


# --- short-mode disk-backed wave selection -----------------------------------


def test_short_mode_wave_select_resumes_from_disk_and_splits_opus_from_sonnet(tmp_path):
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    slots = build_slot_manifest(pack, SIZE_PRESETS["XS"])
    (tmp_path / "room.conf").write_text(
        room_conf_text(
            INDEX_TOTAL=len(slots),
            BLIND_TOTAL=len(slots),
            FLAGGED_TOTAL=len(slots),
            SECTION_DIRS=" ".join(pack.section_dirs()),
            FINDING_PREFIXES="CORP|FIN|TAX|FING|COMM|IP|IT|PROP|EMPL|REG|ENV|INS|PEN|DATA|LIT|OPS|MGMT|TXN|ESG|JV",
        )
    )
    (tmp_path / "_key").mkdir()
    write_anchors_csv(slots, tmp_path / "_key" / "anchors.csv")
    lb_slot = slots[-1].rel_path  # tier-F slot at the end of manifest order
    (tmp_path / "_key" / "findings.yaml").write_text(
        "findings:\n"
        "  - id: JV-1\n"
        "    title: Hidden deadlock\n"
        "    severity: high\n"
        "    workstream: jv\n"
        "    multi_document: false\n"
        f"    source: {lb_slot}\n"
        "    location: Clause 4\n"
        "    substance: Deadlock clause.\n"
    )
    (tmp_path / "_key" / "distractors.yaml").write_text("distractors: []\n")
    (tmp_path / "data-room").mkdir()

    conf = load_room_conf(tmp_path / "room.conf")
    sel1 = select_wave(tmp_path, conf, batch_size=25, max_batches=5)
    assert sel1.mode == "short"
    assert sel1.batches[0].model == "opus"
    assert [s.rel_path for s in sel1.batches[0].slots] == [lb_slot]
    assert all(b.model == "sonnet" for b in sel1.batches[1:])
    assert sel1.anchors_complete is True

    # Write the load-bearing slot to disk; wave 2 must skip it and run entirely on Sonnet.
    target = tmp_path / "data-room" / lb_slot
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Deadlock\n\nContent.\n")

    sel2 = select_wave(tmp_path, conf, batch_size=25, max_batches=5)
    assert sel2.done_before == 1
    assert all(b.model == "sonnet" for b in sel2.batches)
    assert all(lb_slot not in {s.rel_path for s in b.slots} for b in sel2.batches)


# --- build-status.md insertion, carrier sync, and audit recording ------------


def test_insert_new_findings_rows_never_appends_below_auditor():
    template = textwrap.dedent("""\
        # Build status — Project Ashfell

        ## Waves completed

        | Wave | Slots authored | Gate result |
        |---|---|---|
        | 1 | 45 | PASS |

        ## Next wave

        Wave 2, slots 46-90.

        ## Auditor

        Not started.
    """)
    first = insert_new_findings_rows(template, ["| wave1-a-NEW-1 | ENV-2 | environmental |"])
    assert first.index("## New findings") < first.index("## Next wave") < first.index("## Auditor")
    assert first.index("ENV-2") < first.index("## Next wave")

    second = insert_new_findings_rows(first, ["| wave2-b-NEW-1 | OPS-1 | operations |"])
    assert second.index("ENV-2") < second.index("OPS-1") < second.index("## Next wave")
    assert second.count("## New findings") == 1


def test_wave_consolidate_inserts_into_status_and_updates_expected_carriers(tmp_path, capsys):
    (tmp_path / "_key" / "incoming").mkdir(parents=True)
    (tmp_path / "room.conf").write_text(
        room_conf_text(
            ROOM_CODENAME="Project Test",
            FINDING_PREFIXES="CORP|FIN|TAX|FING|COMM|IP|IT|PROP|EMPL|REG|ENV|INS|PEN|DATA|LIT|OPS|MGMT|TXN|ESG|JV",
            EXPECTED_KDP_CARRIERS=1,
        )
    )
    (tmp_path / "_key" / "findings.yaml").write_text(
        "findings:\n"
        "  - id: ENV-1\n"
        "    title: Seed\n"
        "    severity: high\n"
        "    workstream: environmental\n"
        "    multi_document: false\n"
        "    source: 11_environmental-hs/11.1_permits/11.1.1_permits-01.md\n"
        "    substance: Seed.\n"
    )
    (tmp_path / "_key" / "distractors.yaml").write_text("distractors: []\n")
    (tmp_path / "_key" / "build-status.md").write_text(
        "# Build status — Project Test\n\n## Next wave\n\nWave 2.\n\n## Auditor\n\nNot started.\n"
    )
    (tmp_path / "_key" / "incoming" / "wave1-batch-a.yaml").write_text(
        "new_findings:\n"
        "  - id: wave1-batch-a-NEW-1\n"
        "    title: Extra issue\n"
        "    severity: medium\n"
        "    workstream: operations\n"
        "    multi_document: false\n"
        "    source: 16_operations-quality/16.1_qms/16.1.1_qms-01.md\n"
        "    substance: Discovered.\n"
        "labels:\n"
        "  - path: 16_operations-quality/16.1_qms/16.1.1_qms-01.md\n"
        "    document_type: Quality manual\n"
    )

    assert main(["wave-consolidate", "--room", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "EXPECTED_KDP_CARRIERS=2" in out
    assert load_room_conf(tmp_path / "room.conf").get_int("EXPECTED_KDP_CARRIERS") == 2

    status = (tmp_path / "_key" / "build-status.md").read_text()
    assert status.index("## New findings") < status.index("## Next wave") < status.index("## Auditor")
    assert status.index("OPS-1") < status.index("## Next wave")

    # Re-running is idempotent (no duplicate OPS-2 allocated).
    assert main(["wave-consolidate", "--room", str(tmp_path)]) == 0
    assert {f.id for f in load_findings(tmp_path / "_key" / "findings.yaml").findings} == {"ENV-1", "OPS-1"}


_AUDIT_FINDINGS_YAML = (
    "findings:\n"
    "  - id: ENV-1\n"
    "    title: Contamination\n"
    "    severity: critical\n"
    "    workstream: environmental\n"
    "    multi_document: false\n"
    "    source: 11_environmental-hs/11.1_permits/11.1.1_permits-01.md\n"
    "    location: Section 4\n"
    "    substance: Excess contamination.\n"
)


def _audit_room(tmp_path):
    (tmp_path / "_key").mkdir()
    (tmp_path / "room.conf").write_text(room_conf_text(ROOM_CODENAME="Project Audit"))
    (tmp_path / "_key" / "findings.yaml").write_text(_AUDIT_FINDINGS_YAML)
    (tmp_path / "_key" / "distractors.yaml").write_text("distractors: []\n")
    return tmp_path


def test_record_audit_updates_yaml_and_regenerates_findings_md(tmp_path, capsys):
    room = _audit_room(tmp_path)
    verdicts = room / "_key" / "audit" / "verdicts-1.yaml"
    verdicts.parent.mkdir()
    verdicts.write_text(
        "verdicts:\n"
        "  - id: ENV-1\n"
        "    verdict: reachable\n"
        "    note: Reachable from 11.1.1 without the key.\n"
    )
    code = main(["record-audit", "--room", str(room), "--from-yaml", str(verdicts)])
    assert code == 0, capsys.readouterr().err
    findings = load_findings(room / "_key" / "findings.yaml")
    assert findings.by_id["ENV-1"].discoverable_from_blind is True
    assert findings.by_id["ENV-1"].audit_note == "Reachable from 11.1.1 without the key."
    md = (room / "_key" / "findings.md").read_text()
    assert "not yet audited" not in md
    assert "- **Discoverable from blind room:** yes" in md


# A note an auditor could plausibly write after quoting a document: double and
# single quotes, a command substitution, backticks and a newline. Through a
# shell command line any of these could break the command or run something.
_HOSTILE_NOTE = (
    'Reachable from 11.1.1: the letter says "it\'s $(touch pwned) fine" and `id`;\n'
    "second line names 11.2.1 \\ with a backslash"
)


def test_record_audit_from_yaml_round_trips_a_note_with_shell_metacharacters(tmp_path, capsys):
    room = _audit_room(tmp_path)
    verdicts = room / "_key" / "audit" / "verdicts-1.yaml"
    verdicts.parent.mkdir()
    verdicts.write_text(
        yaml.safe_dump(
            {"verdicts": [{"id": "ENV-1", "verdict": "not-reachable", "note": _HOSTILE_NOTE}]},
            sort_keys=False,
        )
    )
    code = main(["record-audit", "--room", str(room), "--from-yaml", str(verdicts)])
    assert code == 0, capsys.readouterr().err
    finding = load_findings(room / "_key" / "findings.yaml").by_id["ENV-1"]
    assert finding.discoverable_from_blind is False
    assert finding.audit_note == _HOSTILE_NOTE
    assert not (room / "pwned").exists()


def test_record_audit_hand_written_block_note_round_trips(tmp_path, capsys):
    """The form /vdr-build tells the model to write by hand: the note in a `|-` block,
    where quotes, `$(...)`, backticks, `#` and backslashes need no escaping."""
    room = _audit_room(tmp_path)
    verdicts = room / "_key" / "audit" / "verdicts-1.yaml"
    verdicts.parent.mkdir()
    verdicts.write_text(
        "verdicts:\n"
        "  - id: ENV-1\n"
        "    verdict: reachable\n"
        "    note: |-\n"
        "      " + _HOSTILE_NOTE.replace("\n", "\n      ") + "\n"
    )
    code = main(["record-audit", "--room", str(room), "--from-yaml", str(verdicts)])
    assert code == 0, capsys.readouterr().err
    assert load_findings(room / "_key" / "findings.yaml").by_id["ENV-1"].audit_note == _HOSTILE_NOTE


@pytest.mark.parametrize(
    "label, text, expected",
    [
        ("not yaml", "verdicts: [\n", "not valid YAML"),
        (
            "python tag",
            "verdicts:\n  - !!python/object/apply:os.system ['touch pwned']\n",
            "not valid YAML",
        ),
        ("bare list", "- id: ENV-1\n  verdict: reachable\n  note: n\n", "mapping with a 'verdicts' list"),
        ("extra top-level key", "verdicts: []\nextra: 1\n", "unknown top-level key"),
        ("empty list", "verdicts: []\n", "no verdicts"),
        ("row not a mapping", "verdicts:\n  - ENV-1\n", "must be a mapping"),
        (
            "unknown field",
            "verdicts:\n  - id: ENV-1\n    verdict: reachable\n    note: n\n    audit_note: n\n",
            "unknown field",
        ),
        ("missing note", "verdicts:\n  - id: ENV-1\n    verdict: reachable\n", "missing field"),
        (
            "yaml boolean verdict",
            "verdicts:\n  - id: ENV-1\n    verdict: yes\n    note: n\n",
            "verdict must be one of",
        ),
        (
            "unknown verdict",
            "verdicts:\n  - id: ENV-1\n    verdict: maybe\n    note: n\n",
            "verdict must be one of",
        ),
        (
            "non-string note",
            "verdicts:\n  - id: ENV-1\n    verdict: reachable\n    note: 123\n",
            "note must be a non-empty string",
        ),
        (
            "blank note",
            "verdicts:\n  - id: ENV-1\n    verdict: reachable\n    note: '  '\n",
            "note must be a non-empty string",
        ),
        (
            "non-string id",
            "verdicts:\n  - id: 7\n    verdict: reachable\n    note: n\n",
            "id must be a non-empty string",
        ),
        (
            "duplicate id",
            "verdicts:\n"
            "  - {id: ENV-1, verdict: reachable, note: a}\n"
            "  - {id: ENV-1, verdict: not-reachable, note: b}\n",
            "more than once",
        ),
    ],
)
def test_record_audit_rejects_malformed_or_unsafe_yaml(tmp_path, capsys, label, text, expected):
    room = _audit_room(tmp_path)
    verdicts = room / "verdicts.yaml"
    verdicts.write_text(text)
    before = (room / "_key" / "findings.yaml").read_text()
    code = main(["record-audit", "--room", str(room), "--from-yaml", str(verdicts)])
    err = capsys.readouterr().err
    assert code == 2, f"{label}: accepted ({err})"
    assert expected in err, f"{label}: {err}"
    assert (room / "_key" / "findings.yaml").read_text() == before
    assert not (room / "_key" / "findings.md").exists()
    assert not (room / "pwned").exists()


def test_record_audit_refuses_the_note_on_the_command_line(tmp_path, capsys):
    """The free-text route is gone: `--id/--verdict/--note` must refuse, write
    nothing, and point at --from-yaml, rather than record a note that has been
    through a shell command line."""
    room = _audit_room(tmp_path)
    before = (room / "_key" / "findings.yaml").read_text()
    code = main([
        "record-audit",
        "--room", str(room),
        "--id", "ENV-1",
        "--verdict", "reachable",
        "--note", "Reachable from 11.1.1 without the key.",
    ])
    err = capsys.readouterr().err
    assert code == 2
    assert "--from-yaml" in err
    assert (room / "_key" / "findings.yaml").read_text() == before
    assert not (room / "_key" / "findings.md").exists()


def test_record_audit_without_from_yaml_refuses(tmp_path, capsys):
    room = _audit_room(tmp_path)
    assert main(["record-audit", "--room", str(room)]) == 2
    assert "--from-yaml" in capsys.readouterr().err


# --- synthvdr.qa --mid-build -------------------------------------------------


def test_qa_mid_build_refuses_combination_with_strict(tmp_path, capsys):
    code = qa_main(["--room", str(tmp_path), "--strict", "--mid-build"])
    assert code == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_qa_mid_build_passes_clean_intermediate_wave_and_still_catches_real_defects(tmp_path, capsys):
    """A partial wave 1 room (only 1 of 2 sections authored, referencing a valid
    wave-2 slot in anchors.csv, missing a wave-2 canonical figure, unaudited
    finding, eval room with no answer-key.jsonl yet) must pass `--mid-build`
    with 0 failures — while still failing on a superseded figure, an undeclared
    xref, an unexpected section dir, or a finding marked unreachable."""
    (tmp_path / "room.conf").write_text(
        room_conf_text(
            ROOM_CODENAME="Project Mid",
            ROOM_ROLE="eval",
            INDEX_TOTAL=2,
            BLIND_TOTAL=2,
            FLAGGED_TOTAL=2,
            EXPECTED_KDP_CARRIERS=1,
            FINDING_PREFIXES="CORP|COMM",
            SECTION_DIRS="01_corporate 05_commercial",
        )
    )
    key = tmp_path / "_key"
    key.mkdir()
    (key / "anchors.csv").write_text(
        "slot_id,tier,rel_path\n"
        "1.1.1,A,01_corporate/1.1_constitutional/1.1.1_constitutional-01.md\n"
        "5.1.1,F,05_commercial/5.1_customer-contracts/5.1.1_customer-contracts-01.md\n"
    )
    (key / "findings.yaml").write_text(
        "findings:\n"
        "  - id: CORP-1\n"
        "    title: Missing consent\n"
        "    severity: high\n"
        "    workstream: corporate\n"
        "    multi_document: false\n"
        "    source: 01_corporate/1.1_constitutional/1.1.1_constitutional-01.md\n"
        "    location: Clause 2\n"
        "    substance: Missing board consent.\n"
    )
    (key / "distractors.yaml").write_text("distractors: []\n")
    (key / "fact-sheet.md").write_text(
        "# Fact sheet\n\n"
        "## Canonical figures\n\n"
        "| Key | Value | Superseded |\n"
        "|---|---|---|\n"
        "| Target revenue | £12.5m | £9.0m |\n"
        "| Enterprise value | £48.0m | |\n"
    )
    (key / "name-check.md").write_text(
        "# Name check\n\n"
        "| Name | Kind | Verdict | Checked | Note |\n"
        "|---|---|---|---|---|\n"
        "| Ashfell Holdings Limited | entity | clear | 2026-12-01 | |\n"
    )

    doc = tmp_path / "data-room" / "01_corporate" / "1.1_constitutional" / "1.1.1_constitutional-01.md"
    doc.parent.mkdir(parents=True)
    # 1,500+ words (above tier-A constitutional floor), references wave-2 slot 5.1.1, carries £12.5m (not £48.0m yet).
    prose = (
        "# Articles of Association of Ashfell Holdings Limited\n\n"
        "Revenue for the financial year stood at £12.5m. See related commercial contract at 5.1.1.\n\n"
        + ("The directors of Ashfell Holdings Limited shall maintain proper statutory registers and observe all requirements of English company law. " * 110)
    )
    doc.write_text(prose)

    # Plain mode fails gates 2, 6, 9, 13, 15, 19.
    assert qa_main(["--room", str(tmp_path)]) == 1
    capsys.readouterr()

    # --mid-build clears every one of those cleanly (0 failures).
    assert qa_main(["--room", str(tmp_path), "--mid-build"]) == 0
    out = capsys.readouterr().out
    assert "0 failed" in out
    assert "SKIP 2 — tree counts: mid-build" in out
    assert "PASS 6 — directory canon: mid-build" in out
    assert "PASS 9 — cross-reference resolution" in out
    assert "PASS 13 — fact-sheet reconciliation: mid-build" in out
    assert "SKIP 15 — discoverability audit: mid-build" in out
    assert "SKIP 19 — eval answer key: mid-build" in out

    # Real defects STILL hard-FAIL under --mid-build:
    # 1. Surviving superseded value (£9.0m) fails Gate 13
    doc.write_text(prose + "\nPrior draft stated £9.0m.\n")
    assert qa_main(["--room", str(tmp_path), "--mid-build"]) == 1
    assert "FAIL 13" in capsys.readouterr().out

    # 2. Undeclared dangling ref (5.9.9 not in anchors.csv) fails Gate 9
    doc.write_text(prose + "\nSee also 5.9.9.\n")
    assert qa_main(["--room", str(tmp_path), "--mid-build"]) == 1
    assert "FAIL 9" in capsys.readouterr().out

    # 3. Unexpected section dir fails Gate 6
    doc.write_text(prose)
    (tmp_path / "data-room" / "99_rogue").mkdir()
    assert qa_main(["--room", str(tmp_path), "--mid-build"]) == 1
    assert "FAIL 6" in capsys.readouterr().out


# --- invariants, twin, write-scanned, render-docx CLI smoke ------------------


def test_workflow_cli_subcommands_invariants_twin_render_docx_and_scanned(xs_room, capsys):
    assert main(["invariants", "--room", str(xs_room)]) == 0
    inv = capsys.readouterr().out
    assert "FLAG_STRING" not in inv
    assert "Room invariants" in inv

    assert main(["twin", "--room", str(xs_room)]) == 0
    capsys.readouterr()

    assert main(["write-scanned", "--room", str(xs_room)]) == 0
    assert (xs_room / "_key" / "scanned.csv").is_file()
    capsys.readouterr()

    assert main(["render-docx", "--room", str(xs_room)]) == 0
    assert (xs_room / "data-room-docx").is_dir()
