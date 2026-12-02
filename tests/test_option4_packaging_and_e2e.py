"""Tests for Option 4: wheel packaging via importlib.resources, [project.scripts],
runtime plugin-vs-package version guard, pluggable domain packs (finding_prefix,
classifier_teams, DOMAIN_PACK), tightened legora-check (.zip & .docx), and
long-mode / eval-room end-to-end coverage."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest

import synthvdr
from synthvdr.__main__ import main as cli_main
from synthvdr.answer_key import CLASSIFIER_TEAMS, answer_key_records
from synthvdr.domain import (
    DEFAULT_DOMAIN_ROOT,
    Archetype,
    DomainError,
    DomainPack,
    Section,
    available_domain_packs,
    domain_root_for_room,
    load_domain,
    resolve_domain_root,
)
from synthvdr.houseforms import families
from synthvdr.lengths import load_lengths
from synthvdr.qa import ALL_GATES
from synthvdr.qa.__main__ import main as qa_main
from synthvdr.qa.runner import PASS, GateContext, run_gates
from synthvdr.roomconf import RoomConfError, domain_pack, load_room_conf
from synthvdr.schema import load_distractors, load_findings
from synthvdr.slots import SIZE_PRESETS, build_slot_manifest, write_anchors_csv
from synthvdr.version_guard import VersionMismatchError, check_plugin_version
from synthvdr.workflow import consolidate_wave
from tests.conftest import gate_ctx, room_conf_text
from tests.test_houseforms import HOUSE, filled

ROOT = Path(__file__).resolve().parent.parent
LEGORA_BUILDER = ROOT / "tools" / "build_legora_pack.py"


# --- 1. Wheel packaging + non-editable import smoke test ---------------------


def test_built_wheel_ships_domain_schemas_pdf_mjs_and_console_scripts(tmp_path):
    """Build a real wheel (non-editable), unpack it into an isolated site dir
    with NO repo checkout siblings beside it, and prove domain packs, lengths,
    and JSON schemas load cleanly via importlib.resources."""
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    res = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", str(wheel_dir), str(ROOT)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        # Environments without setuptools preinstalled (e.g. bare venv) need
        # build isolation; retry normally before failing.
        res = subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(wheel_dir), str(ROOT)],
            capture_output=True,
            text=True,
        )
    assert res.returncode == 0, res.stdout + res.stderr

    wheels = list(wheel_dir.glob("synthvdr-*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as archive:
        names = set(archive.namelist())
        assert "synthvdr/_bundled_domain/ma/sections.yaml" in names
        assert "synthvdr/_bundled_domain/ma/lengths.yaml" in names
        assert "synthvdr/_bundled_schemas/findings.schema.json" in names
        assert "synthvdr/_bundled_schemas/classification-output.schema.json" in names
        assert "synthvdr/render/pdf.mjs" in names
        ep_name = next(n for n in names if n.endswith("entry_points.txt"))
        ep_text = archive.read(ep_name).decode("utf-8")
        assert "synthvdr = synthvdr.__main__:main" in ep_text
        assert "synthvdr-qa = synthvdr.qa.__main__:main" in ep_text

        site = tmp_path / "isolated-site"
        archive.extractall(site)

    # Run a fresh interpreter with ONLY `site` (plus stdlib/venv deps, excluding ROOT)
    # on sys.path to prove zero dependence on repo-root domain/ or schemas/.
    probe = textwrap.dedent(
        f"""\
        import sys
        from pathlib import Path
        root = Path({str(ROOT)!r}).resolve()
        sys.path = [p for p in sys.path if Path(p or '.').resolve() != root]
        sys.path.insert(0, {str(site)!r})
        import synthvdr
        assert Path(synthvdr.__file__).resolve().is_relative_to(Path({str(site)!r}).resolve()), synthvdr.__file__
        from synthvdr.domain import DEFAULT_DOMAIN_ROOT, load_domain
        from synthvdr.lengths import load_lengths
        from synthvdr.jsonschema import validate_against_schema
        pack = load_domain(DEFAULT_DOMAIN_ROOT)
        assert len(pack.sections) == 20
        lengths = load_lengths(DEFAULT_DOMAIN_ROOT, pack)
        assert lengths.bands
        assert validate_against_schema({{"tool": "t", "findings": []}}, "tool-output.schema.json") == []
        """
    )
    run = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stdout + run.stderr


# --- 2. Runtime plugin-vs-package version guard ------------------------------


def test_version_guard_passes_when_matching_and_refuses_mismatch(tmp_path, monkeypatch, capsys):
    assert check_plugin_version(expected_version=synthvdr.__version__) == synthvdr.__version__
    assert cli_main(["version-check", "--expected", synthvdr.__version__]) == 0

    fake_plugin = tmp_path / "plugin"
    (fake_plugin / ".claude-plugin").mkdir(parents=True)
    (fake_plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "synth-vdr", "version": "9.9.9"}), encoding="utf-8"
    )

    with pytest.raises(VersionMismatchError, match="9.9.9"):
        check_plugin_version(plugin_root=fake_plugin)

    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(fake_plugin))
    assert cli_main(["version-check"]) == 2
    assert "9.9.9" in capsys.readouterr().err
    assert qa_main(["--room", str(tmp_path)]) == 2
    assert "9.9.9" in capsys.readouterr().err


# --- 3. Pluggable domain packs (finding_prefix, classifier_teams, DOMAIN_PACK) ---


def test_ma_domain_pack_declares_finding_prefixes_and_classifier_teams():
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    assert "ma" in available_domain_packs()
    assert len(pack.finding_prefixes()) == 20
    fixture_prefixes = load_room_conf(ROOT / "fixtures" / "xs-room" / "room.conf").get("FINDING_PREFIXES")
    assert pack.default_finding_prefixes_str() == fixture_prefixes
    assert pack.classifier_teams == CLASSIFIER_TEAMS
    assert pack.teams_as_of == "0.15.0"


def test_duplicate_finding_prefix_is_rejected():
    arch = {"standard": Archetype("standard", 200, [])}
    s1 = Section(1, "01_a", "A", "ws_a", 0.5, ["sub"], finding_prefix="DUP")
    s2 = Section(2, "02_b", "B", "ws_b", 0.5, ["sub"], finding_prefix="DUP")
    with pytest.raises(DomainError, match="duplicate finding_prefix"):
        DomainPack([s1, s2], arch, "standard", 100, {"ws_a": [], "ws_b": []})


def test_custom_domain_pack_works_end_to_end_via_domain_pack_selector(tmp_path):
    """A custom 2-section domain pack with its own finding_prefix and
    classifier_teams works across answerkey, wave-consolidate, and QA gates
    simply by setting DOMAIN_PACK in room.conf — zero edits to synthvdr/."""
    pack_dir = tmp_path / "custom-pack"
    pack_dir.mkdir()
    (pack_dir / "sections.yaml").write_text(
        textwrap.dedent(
            """\
            teams_as_of: "1.0.0"
            classifier_teams: [alpha-team, beta-team]
            sections:
              - {number: 1, dir_name: 01_alpha, title: Alpha, workstream: alpha, finding_prefix: ALP, weight: 0.5, subsections: [core], core: true, classifier_workstream: alpha-team}
              - {number: 2, dir_name: 02_beta,  title: Beta,  workstream: beta,  finding_prefix: BET, weight: 0.5, subsections: [core], core: true, classifier_workstream: beta-team}
            """
        )
    )
    (pack_dir / "archetypes.yaml").write_text(
        "default_archetype: standard\ntier_f_floor: 20\narchetypes:\n  standard:\n    floor: 30\n    filename_patterns: []\n"
    )
    (pack_dir / "finding-archetypes.yaml").write_text(
        "finding_archetypes:\n  alpha: [Alpha defect]\n  beta: [Beta defect]\n"
    )

    room = tmp_path / "room"
    (room / "_key" / "incoming").mkdir(parents=True)
    (room / "room.conf").write_text(
        room_conf_text(
            ROOM_CODENAME="Project Custom",
            ROOM_ROLE="eval",
            DOMAIN_PACK=str(pack_dir),
            SECTION_DIRS="01_alpha 02_beta",
            FINDING_PREFIXES="ALP|BET",
            INDEX_TOTAL=2,
            BLIND_TOTAL=2,
            FLAGGED_TOTAL=2,
            EXPECTED_KDP_CARRIERS=1,
        )
    )
    conf = load_room_conf(room / "room.conf")
    assert domain_pack(conf) == str(pack_dir)
    assert domain_root_for_room(conf) == pack_dir

    # Write 2 blind docs + anchors + labels + incoming new finding
    for rel in ("01_alpha/1.1_core/1.1.1_core-01.md", "02_beta/2.1_core/2.1.1_core-01.md"):
        p = room / "data-room" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Doc\n\n" + "ordinary text " * 40 + "\n")
    (room / "_key" / "anchors.csv").write_text(
        "slot_id,section,subsection,slug,tier\n"
        "1.1.1,01_alpha,1.1_core,1.1.1_core-01,A\n"
        "2.1.1,02_beta,2.1_core,2.1.1_core-01,F\n"
    )
    (room / "_key" / "findings.yaml").write_text("room: Project Custom\nfindings: []\n")
    (room / "_key" / "incoming" / "wave-1.yaml").write_text(
        textwrap.dedent(
            """\
            labels:
              - path: 01_alpha/1.1_core/1.1.1_core-01.md
                document_type: Alpha memo
              - path: 02_beta/2.1_core/2.1.1_core-01.md
                document_type: Beta memo
            new_findings:
              - id: W1-NEW-1
                title: Custom issue
                severity: high
                workstream: alpha
                multi_document: false
                source: 01_alpha/1.1_core/1.1.1_core-01.md
                location: para 1
                substance: Custom domain defect.
            """
        )
    )

    summary = consolidate_wave(room, conf)
    assert summary.new_findings == {"W1-NEW-1": "ALP-1"}

    assert cli_main(["answerkey", "--room", str(room)]) == 0
    rows = [
        json.loads(line)
        for line in (room / "_key" / "answer-key.jsonl").read_text().splitlines()
    ]
    assert {r["primary_workstream"] for r in rows} == {"alpha-team", "beta-team"}
    assert all(r["teams_as_of"] == "1.0.0" for r in rows)

    # GateContext picks up the custom pack automatically
    ctx = gate_ctx(room, load_findings(room / "_key" / "findings.yaml"))
    assert ctx.domain().finding_prefixes() == {"alpha": "ALP", "beta": "BET"}
    from synthvdr.qa.depth import gate_10_depth
    from synthvdr.qa.integrity import gate_19_eval_answer_key

    assert gate_10_depth(ctx).status == PASS
    assert gate_19_eval_answer_key(ctx).status == PASS


def test_empty_or_unknown_domain_pack_is_refused(tmp_path):
    conf_path = tmp_path / "room.conf"
    conf_path.write_text(room_conf_text(DOMAIN_PACK=""))
    with pytest.raises(RoomConfError, match="DOMAIN_PACK"):
        load_room_conf(conf_path)
    with pytest.raises(DomainError, match="unknown domain pack"):
        resolve_domain_root("nonexistent-domain-pack-xyz")


# --- 4. Tightened legora-check (.zip and .docx verification) -----------------


def test_legora_check_verifies_zip_and_docx_outputs(tmp_path):
    out = tmp_path / "pack"
    res = subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--no-docx", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    # Clean --no-docx pack passes default --check, fails --require-docx
    assert subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--check", "--out", str(out)],
        capture_output=True,
        text=True,
    ).returncode == 0
    req = subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--check", "--require-docx", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert req.returncode == 1
    assert ".docx" in req.stdout

    # Tampering with a zip entry fails --check even though Markdown matches
    zip_path = out / "skills" / "review-a-test-data-room.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("review-a-test-data-room/SKILL.md", "tampered\n")
    bad_zip = subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--check", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert bad_zip.returncode == 1
    assert "review-a-test-data-room.zip" in bad_zip.stdout

    # Deleting a zip fails --check
    zip_path.unlink()
    missing_zip = subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--check", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert missing_zip.returncode == 1
    assert "missing" in missing_zip.stdout

    # Orphaned .docx fails --check
    orphan = out / "skills" / "review-a-test-data-room" / "references" / "orphan.docx"
    orphan.write_bytes(b"not-a-docx")
    bad_docx = subprocess.run(
        [sys.executable, str(LEGORA_BUILDER), "--check", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert bad_docx.returncode == 1
    assert "orphan.docx" in bad_docx.stdout


# --- 5. Eval-room and Long-mode E2E coverage ---------------------------------


def test_eval_room_end_to_end_qa_corrupt_and_classification_scoring(xs_room_readonly, tmp_path, capsys):
    """Full eval-room E2E: ROOM_ROLE=eval + labels + classifier-vocab.txt +
    answer-key.jsonl + manifest -> 22 QA gates (strict clean except renders) ->
    corrupt twin -> score-classification on both clean and corrupted rooms."""
    room = tmp_path / "eval-room"
    shutil.copytree(xs_room_readonly, room)
    conf_path = room / "room.conf"
    conf_text = conf_path.read_text(encoding="utf-8")
    conf_text = conf_text.replace('ROOM_ROLE="exemplar"', 'ROOM_ROLE="eval"')
    if "ROOM_ROLE=" not in conf_text:
        conf_text += 'ROOM_ROLE="eval"\n'
    conf_path.write_text(conf_text, encoding="utf-8")

    blind_docs = sorted(
        p.relative_to(room / "data-room").as_posix()
        for p in (room / "data-room").rglob("*")
        if p.is_file() and p.suffix in (".md", ".csv")
    )
    (room / "_key" / "classifier-vocab.txt").write_text("Corporate filing\n", encoding="utf-8")
    (room / "_key" / "labels.yaml").write_text(
        "labels:\n"
        + "".join(
            f'  - path: "{rel}"\n    document_type: "Corporate filing"\n'
            for rel in blind_docs
        ),
        encoding="utf-8",
    )

    assert cli_main(["answerkey", "--room", str(room)]) == 0
    assert cli_main(["manifest", "--room", str(room), "--built", "2026-12-02"]) == 0
    capsys.readouterr()

    conf = load_room_conf(conf_path)
    ctx = GateContext(
        room=room,
        conf=conf,
        findings=load_findings(room / "_key" / "findings.yaml"),
        distractors=load_distractors(room / "_key" / "distractors.yaml"),
        strict=True,
    )
    run_gates(ctx, ALL_GATES)
    qa_out = capsys.readouterr().out
    assert "FAIL" not in qa_out, qa_out
    skipped = [line for line in qa_out.splitlines() if line.startswith("SKIP")]
    assert all("render" in line for line in skipped), skipped

    # Score classification against clean room (verified provenance)
    manifest = json.loads((room / "_key" / "manifest.json").read_text(encoding="utf-8"))
    clean_key = answer_key_records(room, conf, load_domain(DEFAULT_DOMAIN_ROOT))
    clean_out = tmp_path / "clean-cls.json"
    clean_out.write_text(
        json.dumps(
            {
                "tool": "test-cls/1.0",
                "room_hash": manifest["content_hash"],
                "classifications": [
                    {
                        "source_path": r["source_path"],
                        "document_type": r["document_type"],
                        "primary_workstream": r["primary_workstream"],
                    }
                    for r in clean_key
                ],
            }
        ),
        encoding="utf-8",
    )
    assert cli_main(["score-classification", str(clean_out), "--room", str(room)]) == 0
    score_out = capsys.readouterr().out
    assert "Provenance: verified" in score_out
    assert "100%" in score_out

    # Corrupt twin + score-classification against twin's key & manifest
    assert cli_main(["corrupt", "--room", str(room), "--seed", "7", "--profile", "light"]) == 0
    capsys.readouterr()
    twin_manifest = json.loads((room / "corrupted" / "manifest.json").read_text(encoding="utf-8"))
    twin_key = [
        json.loads(line)
        for line in (room / "corrupted" / "answer-key.jsonl").read_text().splitlines()
    ]
    twin_out = tmp_path / "twin-cls.json"
    twin_out.write_text(
        json.dumps(
            {
                "tool": "test-cls/1.0",
                "room_hash": twin_manifest["content_hash"],
                "classifications": [
                    {
                        "source_path": r["source_path"],
                        "document_type": r["document_type"],
                        "primary_workstream": r["primary_workstream"],
                    }
                    for r in twin_key
                ],
            }
        ),
        encoding="utf-8",
    )
    assert (
        cli_main(
            [
                "score-classification",
                str(twin_out),
                "--room",
                str(room),
                "--key",
                str(room / "corrupted" / "answer-key.jsonl"),
            ]
        )
        == 0
    )
    twin_score_out = capsys.readouterr().out
    assert "Provenance: verified" in twin_score_out
    assert "100%" in twin_score_out


def test_long_mode_house_form_and_derived_contracts_pass_gates_10_21_and_22(tmp_path):
    """Long-mode E2E: valid house form with blanks + derived contracts above
    their band floor with varied prose pass Gates 10, 21 (repetition), and 22."""
    pack = load_domain(DEFAULT_DOMAIN_ROOT)
    lengths = load_lengths(DEFAULT_DOMAIN_ROOT, pack)
    slots = build_slot_manifest(pack, SIZE_PRESETS["M"])
    fam = families(slots, lengths)[0]
    floor = lengths.bands[lengths.row_for_rel_path(fam.house_form.rel_path).band].floor

    (tmp_path / "room.conf").write_text(
        room_conf_text(
            ROOM_CODENAME="Project Long",
            ROOM_ROLE="exemplar",
            DOC_LENGTH="long",
            SECTION_DIRS=" ".join(pack.section_dirs()),
            FINDING_PREFIXES=pack.default_finding_prefixes_str(),
        )
    )
    write_anchors_csv(slots, tmp_path / "_key" / "anchors.csv")

    # Unique non-repeating filler paragraphs so Gate 21 (repetition) stays at 0%
    def unique_clauses(prefix: str, target_words: int) -> str:
        paras = []
        words = 0
        idx = 1
        while words < target_words:
            p = (
                f"Clause {idx}.1 ({prefix} item {idx}): The parties covenant to maintain records "
                f"for schedule ref {prefix}-{idx:04d}, deliver notices within {idx + 5} business days, "
                f"and keep accounting ledgers reconcilable for period {2000 + idx} under English law."
            )
            paras.append(p)
            words += len(p.split())
            idx += 1
        return "\n\n".join(paras)

    house_body = HOUSE + "\n\n" + unique_clauses("house", floor + 100) + "\n"
    derived_base = (
        filled(house_body)
        .replace("within thirty days", "within sixty days")
        .replace("six months'", "three months'")
    )

    hf_path = tmp_path / "data-room" / fam.house_form.rel_path
    hf_path.parent.mkdir(parents=True, exist_ok=True)
    hf_path.write_text(house_body, encoding="utf-8")
    for slot in fam.derived:
        p = tmp_path / "data-room" / slot.rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(derived_base, encoding="utf-8")

    ctx = gate_ctx(tmp_path)
    from synthvdr.qa.depth import gate_10_depth
    from synthvdr.qa.houseforms import gate_22_house_forms
    from synthvdr.qa.repetition import gate_21_repetition

    assert gate_10_depth(ctx).status == PASS
    assert gate_21_repetition(ctx).status == PASS
    assert gate_22_house_forms(ctx).status == PASS
