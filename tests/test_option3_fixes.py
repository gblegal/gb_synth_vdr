"""Regression tests for Option 3: L/XL QA caching & performance, synthvdr.text
extraction, and verified QA gate, scoring, corruption, subset, and JSON schema
fixes."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from synthvdr.answer_key import answer_key_records
from synthvdr.classify_score import (
    ClassificationOutputError,
    ClassificationRecord,
    load_classification_output,
    score_classification,
)
from synthvdr.corrupt import CORRUPTED_DIR, corrupt_room
from synthvdr.domain import DEFAULT_DOMAIN_ROOT, load_domain
from synthvdr.houseforms import derivation_problems, families
from synthvdr.jsonschema import validate_against_schema
from synthvdr.legora_import import key_side
from synthvdr.lengths import load_lengths
from synthvdr.namecheck import extract_candidates, section_rows
from synthvdr.names import mask_cast_names
from synthvdr.qa.houseforms import gate_22_house_forms
from synthvdr.qa.integrity import (
    gate_11_subset,
    gate_13_fact_sheet,
    gate_15_discoverability,
    gate_19_eval_answer_key,
    parse_canonical_figures,
)
from synthvdr.qa.leakage import gate_12_key_containment, gate_14_unchecked_names
from synthvdr.qa.runner import FAIL, PASS, SKIP
from synthvdr.roomconf import load_room_conf
from synthvdr.schema import (
    Distractor,
    Finding,
    FindingSet,
    SchemaError,
    load_distractors,
    load_findings,
)
from synthvdr.score import ToolFinding, ToolOutput, ToolOutputError, load_tool_output, score
from synthvdr.slots import SIZE_PRESETS, build_slot_manifest, write_anchors_csv
from synthvdr.subset import build_subset, check_subset, select_subset
from synthvdr.text import wordcount
from tests.conftest import gate_ctx, room_conf_text
from tests.test_houseforms import HOUSE, filled


# --- 1. synthvdr.text extraction & import isolation --------------------------


def test_top_level_text_consumers_do_not_import_qa():
    """Importing pagereport, houseforms, or text must not drag synthvdr.qa in."""
    code = (
        "import sys; "
        "import synthvdr.text, synthvdr.pagereport, synthvdr.houseforms; "
        "assert 'synthvdr.qa' not in sys.modules, 'synthvdr.qa was imported!'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_wordcount_fast_paths_agree_with_cjk_handling():
    assert wordcount("one two three") == 3
    assert wordcount("The sum of £10.5m — payable on demand.") == 8
    # 4 CJK chars -> 2 words, plus 2 ASCII words = 4
    assert wordcount("hello 東京大阪 world") == 4


# --- 2. GateContext caching --------------------------------------------------


def test_gate_context_caches_blind_files_and_reads(tmp_path, monkeypatch):
    (tmp_path / "room.conf").write_text(room_conf_text())
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_doc.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Doc\n\nBody text.\n", encoding="utf-8")

    import synthvdr.qa.runner as runner_mod

    walk_calls = 0
    real_room_files = runner_mod.room_files

    def counting_walk(root):
        nonlocal walk_calls
        walk_calls += 1
        return real_room_files(root)

    monkeypatch.setattr(runner_mod, "room_files", counting_walk)
    ctx = gate_ctx(tmp_path)
    first = ctx.blind_files()
    second = ctx.blind_files()
    assert first == second == [doc]
    assert walk_calls == 1

    # Read once strictly, reused by lossy/lower/wordcount without re-reading disk
    assert ctx.read_text(doc) == "# Doc\n\nBody text.\n"
    assert ctx.read_text_lossy(doc) == ("# Doc\n\nBody text.\n", False)
    assert ctx.read_text_lower(doc) == "# doc\n\nbody text.\n"
    assert ctx.doc_wordcount(doc, "[FLAGGED]") == 4

    ctx.invalidate_cache()
    ctx.blind_files()
    assert walk_calls == 2


# --- 3. Gate 12 trailing-slash blind spot ------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "See _key for full details.",
        "Stored inside `_key`.",
        "Located in _key.",
        "Path: _key/findings.yaml",
    ],
)
def test_gate_12_catches_key_root_with_or_without_trailing_slash(tmp_path, body):
    (tmp_path / "room.conf").write_text(room_conf_text())
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_articles.md"
    doc.parent.mkdir(parents=True)
    doc.write_text(f"# Articles\n\n{body}\n")
    result = gate_12_key_containment(gate_ctx(tmp_path))
    assert result.status == FAIL


def test_gate_12_ignores_ordinary_identifiers_containing_underscore_key(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text())
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_key-terms.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Key terms\n\nColumns: primary_key, foreign_key, api_key.\n")
    result = gate_12_key_containment(gate_ctx(tmp_path))
    assert result.status == PASS


# --- 4. namecheck.py ### subheadings -----------------------------------------


def test_section_rows_preserves_tables_under_h3_subheadings():
    fact_sheet = textwrap.dedent(
        """\
        # Fact sheet

        ## Invented names

        ### Subsidiaries

        | Name | Kind |
        |---|---|
        | Ashfell Holdings Limited | entity |

        ### Brands

        | Name | Kind |
        |---|---|
        | Fenwick Pro | brand |

        ## Canonical figures

        ### Revenue

        | Key | Value | Superseded |
        |---|---|---|
        | FY25 Revenue | GBP 42.5m | GBP 39.0m |

        ## Other section

        | Name | Kind |
        |---|---|
        | Ignored Brand | brand |
        """
    )
    rows = list(section_rows(fact_sheet, "## invented names"))
    names = {c.text: c.kind for c in extract_candidates(fact_sheet)}
    assert len(rows) >= 2
    assert names["Ashfell Holdings Limited"] == "entity"
    assert names["Fenwick Pro"] == "brand"
    assert "Ignored Brand" not in names

    figs = parse_canonical_figures(fact_sheet)
    assert len(figs) == 1
    assert figs[0].key == "FY25 Revenue"
    assert figs[0].value == "GBP 42.5m"


# --- 5. mask_cast_names word boundaries --------------------------------------


def test_mask_cast_names_enforces_word_boundaries():
    masked = mask_cast_names("Agreement with Cash Ltd and Ash Ltd.", {"Ash Ltd"})
    assert "Cash Ltd" in masked
    assert "Ash Ltd" not in masked


def test_gate_14_flags_cash_ltd_when_only_ash_ltd_is_in_cast(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text())
    (tmp_path / "_key").mkdir()
    (tmp_path / "_key" / "name-check.md").write_text(
        "# Name check\n\n"
        "| Name | Kind | Verdict | Checked | Note |\n"
        "|---|---|---|---|---|\n"
        "| Ash Ltd | entity | clear | 2026-01-01 | ok |\n"
    )
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_doc.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Doc\n\nSigned with Ash Ltd and Cash Ltd.\n")
    result = gate_14_unchecked_names(gate_ctx(tmp_path))
    assert result.status == FAIL
    assert "Cash Ltd" in result.detail


# --- 6. Gate 15 string "false" pass ------------------------------------------


def test_load_findings_rejects_string_discoverable_from_blind(tmp_path):
    path = tmp_path / "findings.yaml"
    path.write_text(
        "findings:\n"
        "  - id: ENV-1\n"
        "    title: Contamination\n"
        "    severity: critical\n"
        "    workstream: environmental\n"
        "    multi_document: false\n"
        "    source: 11_environmental-hs/11.1.1_report.md\n"
        "    substance: High levels.\n"
        '    discoverable_from_blind: "false"\n'
    )
    with pytest.raises(SchemaError, match="discoverable_from_blind"):
        load_findings(path)


def test_gate_15_fails_on_non_boolean_discoverable_from_blind(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text())
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_doc.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Doc\n\nBody.\n")
    bad = Finding(
        id="ENV-1",
        title="t",
        severity="critical",
        workstream="environmental",
        multi_document=False,
        source="01_corporate/1.1.1_doc.md",
        location="s",
        substance="x",
        discoverable_from_blind="false",  # type: ignore[arg-type]
    )
    result = gate_15_discoverability(gate_ctx(tmp_path, FindingSet([bad], "Test")))
    assert result.status == FAIL
    assert "non-boolean" in result.detail
    assert "ENV-1" in result.detail


# --- 7. Gate 19 classifier-vocab.txt -----------------------------------------


def test_gate_19_enforces_classifier_vocab_when_present(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text(ROOM_ROLE="eval"))
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_constitutional-01.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Articles\n")
    key_root = tmp_path / "_key"
    key_root.mkdir()
    (key_root / "labels.yaml").write_text(
        'labels:\n  - path: "01_corporate/1.1.1_constitutional-01.md"\n'
        '    document_type: "Drifted type name"\n'
    )
    conf = load_room_conf(tmp_path / "room.conf")
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    records = answer_key_records(tmp_path, conf, pack)
    (key_root / "answer-key.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    # Without classifier-vocab.txt it passes; once classifier-vocab.txt exists it must FAIL.
    assert gate_19_eval_answer_key(gate_ctx(tmp_path)).status == PASS

    (key_root / "classifier-vocab.txt").write_text("Articles of association\n")
    result = gate_19_eval_answer_key(gate_ctx(tmp_path))
    assert result.status == FAIL
    assert "Drifted type name" in result.detail


# --- 8. Gate 22 unbuilt / missing house form / from-scratch ------------------


def test_derivation_problems_rejects_from_scratch_document():
    from_scratch = textwrap.dedent(
        """\
        # Bespoke Master Services Agreement

        Executed on 10 May 2026 between Ashfell Components Limited and Northbridge plc.

        1.1 The vendor shall provide consulting services on a time-and-materials basis.

        1.2 Invoices are due within forty-five calendar days of presentation.

        1.3 Liability is capped at the fees paid in the preceding twelve months.

        1.4 Disputes shall be referred to LCIA arbitration in London.
        """
    )
    problems = derivation_problems(HOUSE, from_scratch)
    assert any("from scratch" in p for p in problems)


def test_gate_22_skips_unbuilt_room_and_fails_orphaned_derived_without_house(tmp_path):
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    lengths = load_lengths(DEFAULT_DOMAIN_ROOT, pack)
    all_sections = " ".join(pack.section_dirs())
    (tmp_path / "room.conf").write_text(
        room_conf_text(SECTION_DIRS=all_sections, DOC_LENGTH="long")
    )
    slots = build_slot_manifest(pack, SIZE_PRESETS["M"])
    write_anchors_csv(slots, tmp_path / "_key" / "anchors.csv")

    # 0 house forms on disk -> SKIP, never PASS
    unbuilt = gate_22_house_forms(gate_ctx(tmp_path))
    assert unbuilt.status == SKIP

    # Derived contract present while its house form is absent -> FAIL
    fam = families(slots, lengths)[0]
    derived_path = tmp_path / "data-room" / fam.derived[0].rel_path
    derived_path.parent.mkdir(parents=True)
    derived_path.write_text(filled())
    orphaned = gate_22_house_forms(gate_ctx(tmp_path))
    assert orphaned.status == FAIL
    assert fam.house_form.slot_id in orphaned.detail


# --- 9. score.py shared-location distractors ---------------------------------


def test_score_credits_all_distractors_sharing_one_location():
    loc = "11_environmental-hs/11.4_hse-notices/11.4.1_notice.md"
    fs = FindingSet(
        [
            Finding(
                id="ENV-1",
                title="Real",
                severity="high",
                workstream="environmental",
                multi_document=False,
                source="11_environmental-hs/11.2_reports/11.2.1_report.md",
                location="p.1",
                substance="Real issue.",
            )
        ],
        "Test",
    )
    dxs = [
        Distractor(id="DX-1", title="Trap 1", location=loc, resolution="r1.md"),
        Distractor(id="DX-2", title="Trap 2", location=loc, resolution="r2.md"),
    ]
    out = ToolOutput(
        tool="acme/1.0",
        room_hash="",
        findings=[ToolFinding(title="Alarm", severity="high", documents=[loc], summary="...")],
    )
    card = score(out, fs, dxs)
    assert card.false_alarms == ["DX-1", "DX-2"]


# --- 10. classify_score unsure=True type credit ------------------------------


def test_classify_score_does_not_credit_document_type_when_unsure():
    key = [
        ClassificationRecord(
            source_path="01_corporate/a.md",
            document_type="Articles of association",
            primary_workstream="corporate",
        )
    ]
    out_records = [
        ClassificationRecord(
            source_path="01_corporate/a.md",
            document_type="Articles of association",
            primary_workstream="corporate",
            unsure=True,
        )
    ]
    from synthvdr.classify_score import ClassificationOutput

    card = score_classification(ClassificationOutput("tool/1", "", out_records), key)
    assert card.unsure == 1
    assert card.primary_correct == 0
    assert card.type_correct == 0


# --- 11. legora_import "unflagged" paths -------------------------------------


def test_legora_import_key_side_accepts_unflagged_and_rejects_flagged():
    sections = ["01_corporate"]
    markers = {"_key", "flagged"}
    assert key_side("/workspace/data-room-unflagged/01_corporate/a.md", sections, markers) is False
    assert key_side("/workspace/unflagged/01_corporate/a.md", sections, markers) is False
    assert key_side("/workspace/data-room-flagged/01_corporate/a.md", sections, markers) is True
    assert key_side("/workspace/data-room-subset-flagged/01_corporate/a.md", sections, markers) is True
    assert key_side("/workspace/flagged_copy/01_corporate/a.md", sections, markers) is True


# --- 12. corrupt.py APFS case-collision & depth tell -------------------------


def test_corrupt_avoids_case_insensitive_collisions_and_preserves_subsection_depth(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text(ROOM_ROLE="eval"))
    docs = {
        "01_corporate/1.1_constitutional/1.1.1_alpha.md": "# A\n\nBody A.\n" * 40,
        "01_corporate/1.1_constitutional/1.1.2_beta.md": "# B\n\nBody B.\n" * 40,
        "02_financial/2.1_accounts/2.1.1_accounts.md": "# Fin\n\nBody Fin.\n" * 40,
        "02_financial/2.2_audit/2.2.1_audit.md": "# Audit\n\nBody Audit.\n" * 40,
    }
    for rel, body in docs.items():
        p = tmp_path / "data-room" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    key_root = tmp_path / "_key"
    key_root.mkdir()
    key_rows = [
        {
            "source_path": rel,
            "document_type": "Articles of association",
            "primary_workstream": "corporate",
            "secondary_workstreams": [],
        }
        for rel in sorted(docs)
    ]
    (key_root / "answer-key.jsonl").write_text("".join(json.dumps(r) + "\n" for r in key_rows))
    conf = load_room_conf(tmp_path / "room.conf")

    profile = {
        "rename_rate": 1.0,
        "misfile_rate": 1.0,
        "noise_rate": 0.0,
        "noise_char_rate": 0.0,
        "truncate_rate": 0.0,
    }
    report = corrupt_room(tmp_path, conf, seed=42, profile=profile)
    assert report.misfiled == 4
    log_rows = [
        json.loads(line)
        for line in (tmp_path / CORRUPTED_DIR / "log.jsonl").read_text().splitlines()
    ]
    # Every misfiled document must land at subsection depth (section/subsection/file)
    for row in log_rows:
        assert len(Path(row["corrupted"]).parts) == 3, f"depth tell in {row['corrupted']}"
    # Every corrupted path must be unique case-insensitively
    folded = [row["corrupted"].casefold() for row in log_rows]
    assert len(set(folded)) == len(folded)


def test_corrupt_deduplicates_case_only_collision_when_rename_matches_another_file(
    tmp_path, monkeypatch
):
    import synthvdr.corrupt as corrupt_mod

    (tmp_path / "room.conf").write_text(room_conf_text(ROOM_ROLE="eval"))
    docs = {
        "01_corporate/1.1_constitutional/a.md": "A\n",
        "01_corporate/1.1_constitutional/b.md": "B\n",
    }
    for rel, body in docs.items():
        p = tmp_path / "data-room" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    key_root = tmp_path / "_key"
    key_root.mkdir()
    (key_root / "answer-key.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "source_path": rel,
                    "document_type": "Articles of association",
                    "primary_workstream": "corporate",
                    "secondary_workstreams": [],
                }
            )
            + "\n"
            for rel in sorted(docs)
        )
    )
    # Force b.md to rename to "A" (case-only collision with a.md!)
    monkeypatch.setattr(corrupt_mod, "_rename", lambda seed, rel, stem: "A" if stem == "b" else stem)
    conf = load_room_conf(tmp_path / "room.conf")
    profile = {
        "rename_rate": 1.0,
        "misfile_rate": 0.0,
        "noise_rate": 0.0,
        "noise_char_rate": 0.0,
        "truncate_rate": 0.0,
    }
    corrupt_room(tmp_path, conf, seed=1, profile=profile)
    out_docs = sorted(
        p.relative_to(tmp_path / CORRUPTED_DIR / "data-room").as_posix()
        for p in (tmp_path / CORRUPTED_DIR / "data-room").rglob("*.md")
    )
    assert len(out_docs) == 2
    assert len({p.casefold() for p in out_docs}) == 2


# --- 13. subset.py distractor resolutions & Gate 11 --------------------------


def test_subset_keeps_distractor_resolutions_and_gate_11_checks_them(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text())
    docs = [f"01_corporate/1.1_constitutional/1.1.{n}_doc.md" for n in range(1, 11)]
    for rel in docs:
        p = tmp_path / "data-room" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n")
    (tmp_path / "_key").mkdir()
    conf = load_room_conf(tmp_path / "room.conf")
    fs = FindingSet(
        [
            Finding(
                id="CORP-1",
                title="Finding",
                severity="high",
                workstream="corporate",
                multi_document=False,
                source=docs[0],
                location="p.1",
                substance="Issue.",
            )
        ],
        "Test",
    )
    dx = Distractor(id="DX-1", title="Trap", location=docs[1], resolution=docs[2])

    # With room for 4 docs, both location and resolution travel together
    selected = select_subset(tmp_path, conf, fs, total=4, distractors=[dx])
    assert docs[1] in selected and docs[2] in selected

    # With room for only 2 docs (1 evidence + 1 slot), location must NOT enter without resolution
    tight = select_subset(tmp_path, conf, fs, total=2, distractors=[dx])
    assert len(tight) == 2
    assert not (docs[1] in tight and docs[2] not in tight)

    # build_subset + Gate 11: removing the resolution breaks reconciliation
    report = build_subset(tmp_path, conf, fs, total=4, out_dir=tmp_path / "subset", distractors=[dx])
    assert report.complete
    assert gate_11_subset(gate_ctx(tmp_path, fs, distractors=[dx])).status == PASS

    (tmp_path / "subset" / docs[2]).unlink()
    broken = check_subset(fs, tmp_path / "subset", distractors=[dx])
    assert not broken.complete
    assert any("DX-1" in e and "resolution" in e for e in broken.errors)
    assert gate_11_subset(gate_ctx(tmp_path, fs, distractors=[dx])).status == FAIL


# --- 14. JSON schema enforcement ---------------------------------------------


def test_json_schemas_are_enforced_by_loaders(tmp_path):
    # findings.schema.json: unexpected property rejected
    bad_findings = tmp_path / "findings.yaml"
    bad_findings.write_text("findings: []\nextra_top_key: 1\n")
    with pytest.raises(SchemaError, match="findings.schema.json"):
        load_findings(bad_findings)

    # distractors.schema.json: unexpected property rejected
    bad_dx = tmp_path / "distractors.yaml"
    bad_dx.write_text(
        "distractors:\n"
        "  - id: DX-1\n"
        "    title: T\n"
        "    location: a.md\n"
        "    resolution: b.md\n"
        "    bogus: true\n"
    )
    with pytest.raises(SchemaError, match="distractors.schema.json"):
        load_distractors(bad_dx)

    # tool-output.schema.json: invalid severity enum rejected
    bad_tool = tmp_path / "tool.json"
    bad_tool.write_text(
        json.dumps(
            {
                "tool": "acme/1.0",
                "findings": [{"title": "T", "severity": "urgent", "documents": []}],
            }
        )
    )
    with pytest.raises(ToolOutputError, match="tool-output.schema.json"):
        load_tool_output(bad_tool)

    # classification-output.schema.json: unexpected top-level property rejected,
    # while extra per-record properties stay allowed
    bad_cls = tmp_path / "cls.json"
    bad_cls.write_text(
        json.dumps(
            {
                "tool": "cls/1.0",
                "unexpected_wrapper_field": True,
                "classifications": [{"source_path": "01_corporate/a.md"}],
            }
        )
    )
    with pytest.raises(ClassificationOutputError, match="classification-output.schema.json"):
        load_classification_output(bad_cls)

    good_cls = tmp_path / "cls_ok.json"
    good_cls.write_text(
        json.dumps(
            {
                "tool": "cls/1.0",
                "classifications": [
                    {"source_path": "01_corporate/a.md", "confidence": 0.99}
                ],
            }
        )
    )
    assert len(load_classification_output(good_cls).records) == 1
    assert validate_against_schema(
        {"tool": "acme/1.0", "findings": []}, "tool-output.schema.json"
    ) == []


# --- 15. Gate 13 fast _runs parity with Unicode superscripts -----------------


def test_gate_13_fast_runs_handles_superscript_footnotes_and_currency(tmp_path):
    (tmp_path / "room.conf").write_text(room_conf_text())
    (tmp_path / "_key").mkdir()
    (tmp_path / "_key" / "fact-sheet.md").write_text(
        "# Fact sheet\n\n## Canonical figures\n\n"
        "| Key | Value | Superseded |\n|---|---|---|\n"
        "| Consideration | £725m | £700m |\n"
    )
    doc = tmp_path / "data-room" / "01_corporate" / "1.1.1_spa.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# SPA\n\nTotal consideration is £725m¹ (not £3700m).\n")
    result = gate_13_fact_sheet(gate_ctx(tmp_path))
    assert result.status == PASS, result.detail
