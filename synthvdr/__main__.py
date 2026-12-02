"""CLI: python3 -m synthvdr {score|score-classification|answerkey|corrupt|manifest|pages|import-legora-review|export-key} ...

`score <tool-output> --room PATH [--baseline FILE]` scores a findings report;
`score-classification <output> --room PATH [--key FILE]` scores a
classification run against `_key/answer-key.jsonl` (or the key named by
--key — e.g. the corrupted twin's); `answerkey` builds that key from
`_key/labels.yaml`; `corrupt` writes the deliberately dirtied twin under
`corrupted/` (or `--out`) so eval runs are not scored against a suspiciously
clean room, and gives the twin its own manifest so a run against it can be
verified rather than only assumed; `manifest` writes `_key/manifest.json`,
the clean room's content hash, which is /vdr-package's step 4; `pages` reports
a long room's rendered page counts per length band, or with `--estimate` the
size of its scan trees before rendering.

`import-legora-review <report.md|.docx> --room PATH --out FILE [--cut DIR]
[--tool NAME] [--drop-unknown] [--allow-wide-issues]` turns a report from Legora's
`review-a-test-data-room` skill into a tool output `score` reads (see
synthvdr.legora_import); `export-key --room PATH --out DIR` writes a room's
key, and only its key, for a Legora explain project (see synthvdr.export_key).

This is the package-level entry point (`python3 -m synthvdr ...`), distinct
from `synthvdr/qa/__main__.py` (`python3 -m synthvdr.qa`, the room QA gate
runner). `python -m synthvdr.qa` never executes this module — it runs
straight to `synthvdr/qa/__main__.py` because `synthvdr.qa` is itself a
package with its own `__main__.py`; this file only matters for `python -m
synthvdr` directly. The two CLIs do not share process, argv, or exit-code
conventions beyond the general shape borrowed below.

`_key/adjudications.yaml` is auto-loaded from the room, the same way
findings.yaml and distractors.yaml already are — there is no --adjudications
flag, deliberately, so there is only one convention for how an answer-key
artefact reaches this CLI. Applied only to the primary tool output being
scored, never to --baseline: adjudications reference tool_index positions
in one specific ToolOutput.findings list, and a baseline run is ordinarily a
different tool output entirely.

Exit codes: 0 on success — including a run whose provenance could not be
verified, because the usual reason `_key/manifest.json` is missing is that
this room has not been through /vdr-package yet, and that is reported
plainly inside the rendered scorecard rather than being treated as a
failure. 2 if room.conf or the answer key could not be loaded, if the tool
output (or --baseline file) could not be read or parsed — including a
structurally invalid tool-output file (synthvdr.score.ToolOutputError:
e.g. a JSON root that is not an object, or a markdown report with no
parseable findings at all) — if the tool output's room_hash provably names
a different room than the one being scored (synthvdr.score.ProvenanceError),
or if `_key/adjudications.yaml` exists but is malformed or cannot be
reconciled against this run (synthvdr.score.AdjudicationError) — grouped
with the other could-not-even-run failures, not with a scoring result,
because in every one of these cases no trustworthy scorecard was produced
at all.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .manifest import MANIFEST_NAME
from .roomconf import RoomConfError, load_room_conf
from .schema import FindingSet, SchemaError, load_distractors, load_findings
from .score import (
    AdjudicationError,
    ProvenanceError,
    ToolOutput,
    ToolOutputError,
    check_provenance,
    diff_scorecards,
    load_adjudications_for_room,
    load_tool_output,
    normalize_render_output,
    render_scorecard,
    score,
)


def _refuse(command: str, message: object) -> int:
    """Print `message` on stderr as one line, prefixed with the command, and
    return 2, the could-not-run exit code. One line because room.conf and
    answer-key errors can carry newlines, and this is what a user reads."""
    print(f"synthvdr {command}: {message}".replace("\n", " "), file=sys.stderr)
    return 2


def _load_room(room: Path):
    conf = load_room_conf(room / "room.conf")
    key_root = room / conf.get("KEY_ROOT")
    findings_path = key_root / "findings.yaml"
    distractors_path = key_root / "distractors.yaml"
    findings = load_findings(findings_path) if findings_path.is_file() else FindingSet([], "")
    distractors = load_distractors(distractors_path) if distractors_path.is_file() else []
    return conf, findings, distractors


def _load_output(path: Path) -> tuple[ToolOutput | None, str | None]:
    try:
        return load_tool_output(path), None
    except OSError as exc:
        return None, f"could not read {path}: {exc}"
    except (ValueError, ToolOutputError) as exc:
        return None, f"could not parse {path}: {exc}"


def _run_score(args: argparse.Namespace) -> int:
    try:
        conf, findings, distractors = _load_room(args.room)
    except (RoomConfError, SchemaError) as exc:
        return _refuse("score", exc)
    key_root = args.room / conf.get("KEY_ROOT")

    output, error = _load_output(args.tool_output)
    if error is not None:
        return _refuse("score", error)

    try:
        provenance = check_provenance(args.room, output, manifest_path=key_root / MANIFEST_NAME)
    except ProvenanceError as exc:
        return _refuse("score", exc)

    output = normalize_render_output(output, provenance.render_extension)

    baseline_output = None
    if args.baseline is not None:
        baseline_output, error = _load_output(args.baseline)
        if error is not None:
            return _refuse("score", f"baseline {error}")
        try:
            baseline_provenance = check_provenance(
                args.room, baseline_output, manifest_path=key_root / MANIFEST_NAME
            )
        except ProvenanceError as exc:
            return _refuse("score", f"baseline {exc}")
        baseline_output = normalize_render_output(
            baseline_output, baseline_provenance.render_extension
        )

    try:
        adjudications, adjudication_summary = load_adjudications_for_room(
            args.room, output, findings, key_root=key_root
        )
    except AdjudicationError as exc:
        return _refuse("score", exc)

    card = score(output, findings, distractors, adjudications=adjudications)
    print(
        render_scorecard(
            card, output, findings, provenance=provenance, adjudication_summary=adjudication_summary
        )
    )

    if baseline_output is not None:
        baseline_card = score(baseline_output, findings, distractors)
        print()
        print(diff_scorecards(baseline_card, card))

    return 0


def _run_score_classification(args) -> int:
    """`score-classification <output> --room .` — the classification twin of
    `score`, graded against `_key/answer-key.jsonl` rather than
    findings.yaml. Same provenance discipline (a proven room_hash mismatch
    aborts before any scorecard prints; a missing hash scores UNVERIFIED),
    same exit-code convention: 2 groups every could-not-even-run failure —
    an unloadable room.conf or key, an unparseable output, and a coverage
    mismatch between output and key, because a score over a different
    document set than the key's is not a partial result, it is a wrong one.
    """
    from .classify_score import (
        ClassificationOutputError,
        ClassificationScoreError,
        load_classification_key,
        load_classification_output,
        normalize_render_classification_output,
        render_classification_scorecard,
        score_classification,
    )

    try:
        conf = load_room_conf(args.room / "room.conf")
    except RoomConfError as exc:
        return _refuse("score-classification", exc)

    try:
        output = load_classification_output(args.tool_output)
    except OSError as exc:
        return _refuse("score-classification", f"could not read {args.tool_output}: {exc}")
    except (ValueError, ClassificationOutputError) as exc:
        return _refuse("score-classification", f"could not parse {args.tool_output}: {exc}")

    # A run scored against the corrupted twin is a run against a different
    # room: its documents were renamed, misfiled and noised, so its hash is
    # its own. Provenance is checked against the manifest beside the key in
    # use — `corrupted-heavy/manifest.json` for a `--key
    # corrupted-heavy/answer-key.jsonl` run — which is what makes a twin run
    # verifiable at all rather than permanently UNVERIFIED.
    manifest_path = (args.key.parent if args.key else args.room / conf.get("KEY_ROOT")) / MANIFEST_NAME
    try:
        provenance = check_provenance(args.room, output, manifest_path=manifest_path)
    except ProvenanceError as exc:
        return _refuse("score-classification", exc)

    try:
        output = normalize_render_classification_output(output, provenance.render_extension)
        key = load_classification_key(args.room, conf, key_path=args.key)
        card = score_classification(output, key)
    except (ClassificationScoreError, ClassificationOutputError) as exc:
        return _refuse("score-classification", exc)

    print(render_classification_scorecard(card, output, provenance=provenance))
    return 0


def _run_corrupt(args) -> int:
    """`corrupt --room . [--seed N] [--profile light|heavy] [--out DIR]` —
    write the corrupted twin. The profile name is validated here rather than via
    argparse choices so an unknown name returns 2 through the same
    plain-stderr path as every other could-not-even-run failure, instead
    of argparse's SystemExit."""
    from .corrupt import PROFILES, CorruptError, corrupt_room

    if args.profile not in PROFILES:
        print(
            f"synthvdr corrupt: unknown profile {args.profile!r} — the "
            f"profiles are: {', '.join(sorted(PROFILES))}",
            file=sys.stderr,
        )
        return 2
    try:
        conf = load_room_conf(args.room / "room.conf")
        report = corrupt_room(
            args.room,
            conf,
            seed=args.seed,
            profile=PROFILES[args.profile],
            out_dir=args.out,
        )
    except (RoomConfError, CorruptError) as exc:
        return _refuse("corrupt", exc)
    print(
        f"{conf.get('ROOM_CODENAME')} — corrupted twin written to "
        f"{report.out} (seed {args.seed}, profile {args.profile}): "
        f"{report.documents} documents — {report.renamed} renamed, "
        f"{report.misfiled} misfiled, {report.noised} noised, "
        f"{report.truncated} truncated. The answer key follows the mess; "
        "the truth does not."
    )
    return 0


def _run_answerkey(args) -> int:
    from .answer_key import (
        VOCABULARY_NAME,
        AnswerKeyError,
        build_answer_key,
        load_vocabulary,
    )
    from .domain import DomainError, domain_root_for_room, load_domain

    try:
        conf = load_room_conf(args.room / "room.conf")
    except RoomConfError as exc:
        return _refuse("answerkey", exc)

    # An explicit --vocabulary wins; otherwise the room's own copy is used when it
    # has one. Defaulting matters more than it looks: the check is the only thing
    # standing between a free-typed label and a key that scores a drift as a
    # classifier miss, and before this it was skipped entirely whenever the flag
    # was forgotten — silently, with a written key to show for it.
    vocabulary_path = args.vocabulary
    if vocabulary_path is None:
        candidate = args.room / conf.get_relative_path("KEY_ROOT") / VOCABULARY_NAME
        vocabulary_path = candidate if candidate.is_file() else None
    elif not vocabulary_path.is_file():
        print(
            f"synthvdr answerkey: no vocabulary file at {vocabulary_path}",
            file=sys.stderr,
        )
        return 2

    vocabulary = load_vocabulary(vocabulary_path) if vocabulary_path else None
    # Only an eval room is warned. An exemplar room has no classifier vocabulary
    # by definition — it teaches the classifier rather than scoring it — so the
    # warning would be noise there, and noise is how a real warning gets ignored.
    if vocabulary is None and conf.values.get("ROOM_ROLE") == "eval":
        print(
            "synthvdr answerkey: no classifier vocabulary given and none at "
            f"{conf.get('KEY_ROOT')}/{VOCABULARY_NAME} — this is an eval room, "
            "so its labels are going into the key unchecked against the "
            "classifier's document list.",
            file=sys.stderr,
        )

    try:
        pack = load_domain(domain_root_for_room(conf))
        out = build_answer_key(args.room, conf, pack, vocabulary=vocabulary)
    except (RoomConfError, DomainError, AnswerKeyError) as exc:
        return _refuse("answerkey", exc)
    lines = out.read_text(encoding="utf-8").count("\n")
    print(f"{conf.get('ROOM_CODENAME')} — answer key written to {out}: {lines} documents.")
    return 0


def _run_manifest(args) -> int:
    """`manifest --room . [--built YYYY-MM-DD]` — write `_key/manifest.json`.

    Step 4 of /vdr-package. The hash construction used to be a code block in
    that skill's markdown, run by the agent with an instruction never to
    retype it; it lives in `synthvdr.manifest` now, tested, with the skill
    running this command. `check_provenance` compares the result as a plain
    string, so a hash built even slightly differently does not fail loudly —
    it reports that a correct tool output came from a different room.

    The clock is read HERE and nowhere deeper: `synthvdr.manifest` takes
    `built` as a value, because determinism is a project-wide rule and the
    corrupted twin's manifest (which must stay byte-identical for a given
    room, seed and profile) carries no date at all. `--built` makes this
    command reproducible for anyone who needs it to be.
    """
    from datetime import date

    from . import __version__
    from .manifest import (
        build_room_manifest,
        collect_render_manifests,
        compute_content_hash,
        write_manifest,
    )

    try:
        conf = load_room_conf(args.room / "room.conf")
    except RoomConfError as exc:
        return _refuse("manifest", exc)

    blind_rel = conf.get_relative_path("BLIND_TREE")
    blind_root = args.room / blind_rel
    if not blind_root.is_dir():
        print(
            f"synthvdr manifest: no blind tree at {blind_root} — there is "
            "nothing to hash, so a manifest here would certify an empty room",
            file=sys.stderr,
        )
        return 2

    key_root = args.room / conf.get_relative_path("KEY_ROOT")
    findings_count = 0
    findings_path = key_root / "findings.yaml"
    if findings_path.is_file():
        try:
            findings_count = len(load_findings(findings_path).findings)
        except SchemaError as exc:
            return _refuse("manifest", exc)

    content_hash, documents = compute_content_hash(blind_root)
    renders = collect_render_manifests(
        args.room,
        blind_rel.rstrip("/"),
        key_root=key_root,
        synthvdr_version=__version__,
        scan_profile=conf.values.get("SCAN_PROFILE"),
    )
    manifest = build_room_manifest(
        room_codename=conf.get("ROOM_CODENAME"),
        content_hash=content_hash,
        documents=documents,
        findings=findings_count,
        built=args.built or date.today().isoformat(),
        renders=renders or None,
    )
    out = key_root / MANIFEST_NAME
    write_manifest(out, manifest)
    lines = [
        f"{manifest['room']} — manifest written to {out}: {documents} documents, "
        f"{findings_count} findings.",
        f"content_hash: {content_hash}",
    ]
    for render_name, entry in renders.items():
        lines.append(
            f"render {render_name}: {entry['content_hash']} ({entry['documents']} documents)"
        )
    lines.append(
        "Hand that hash to whoever produces the tool output scored against this "
        "room; it belongs in the output's own room_hash field."
    )
    print("\n".join(lines))
    return 0


def _run_pages(args) -> int:
    """`pages --room . [--estimate]` — see synthvdr.pagereport."""
    from .domain import DomainError, domain_root_for_room, load_domain
    from .lengths import load_lengths
    from .pagereport import page_report, scan_estimate
    from .roomconf import doc_length

    try:
        conf = load_room_conf(args.room / "room.conf")
    except RoomConfError as exc:
        return _refuse("pages", exc)
    blind_rel = conf.get_relative_path("BLIND_TREE")
    blind = args.room / blind_rel
    if args.estimate:
        scanned = args.room / conf.get_relative_path("KEY_ROOT") / "scanned.csv"
        if not scanned.is_file():
            print(f"synthvdr pages: no {scanned} — write it first (/vdr-package step 3)", file=sys.stderr)
            return 2
        print(scan_estimate(blind, scanned))
        return 0
    if doc_length(conf) != "long":
        print("DOC_LENGTH is short — there are no length bands to report")
        return 0
    try:
        dom_root = domain_root_for_room(conf)
        lengths = load_lengths(dom_root, load_domain(dom_root))
    except DomainError as exc:
        return _refuse("pages", exc)
    for line in page_report(blind, args.room / f"{blind_rel.rstrip('/')}-pdf", lengths):
        print(line)
    return 0


def _run_import_legora_review(args) -> int:
    """`import-legora-review <report> --room . --out FILE [--cut DIR] [--tool NAME]
    [--drop-unknown] [--allow-wide-issues]` — see synthvdr.legora_import.

    Its own refusals are printed as written rather than flattened onto one
    line like the other commands' errors: a refusal lists every path the cut
    does not hold, and a list is only readable one to a line."""
    from .legora_import import (
        LegoraImportError,
        check_out,
        import_review,
        render_summary,
        write_output,
    )

    try:
        check_out(args.out, args.room, args.cut)
        result = import_review(
            args.report,
            args.room,
            cut=args.cut,
            tool=args.tool,
            drop_unknown=args.drop_unknown,
            allow_wide=args.allow_wide_issues,
        )
    except RoomConfError as exc:
        return _refuse("import-legora-review", exc)
    except LegoraImportError as exc:
        print(f"synthvdr import-legora-review: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"synthvdr import-legora-review: could not read {args.report}: {exc}", file=sys.stderr)
        return 2
    try:
        write_output(result, args.out)
    except OSError as exc:
        print(f"synthvdr import-legora-review: could not write {args.out}: {exc}", file=sys.stderr)
        return 2
    print(render_summary(result, args.out))
    return 0


def _run_export_key(args) -> int:
    """`export-key --room . --out DIR` — see synthvdr.export_key."""
    from .export_key import ExportKeyError, export_key

    try:
        report = export_key(args.room, args.out)
    except (RoomConfError, SchemaError, ExportKeyError) as exc:
        return _refuse("export-key", exc)
    print(
        f"Answer key exported to {report.out}: findings.md ({report.findings} findings), "
        f"distractors.md ({report.distractors}), flagged/ ({report.flagged} documents).\n"
        "Upload this folder, and only this folder, to a Legora project of its own for "
        "explain-a-planted-finding. Never put it beside a blind room."
    )
    return 0


def _run_wave_select(args) -> int:
    from .domain import DomainError
    from .workflow import WorkflowError, format_wave_selection, select_wave

    try:
        conf = load_room_conf(args.room / "room.conf")
        selection = select_wave(
            args.room,
            conf,
            figure_homes=args.figure_home or (),
            budget=args.budget,
            batch_size=args.batch_size,
            max_batches=args.max_batches,
            seed_derived=not args.no_seed,
        )
    except (RoomConfError, SchemaError, DomainError, WorkflowError, ValueError) as exc:
        return _refuse("wave-select", exc)
    print(format_wave_selection(selection))
    return 0


def _run_invariants(args) -> int:
    from .workflow import WorkflowError, format_author_invariants

    try:
        conf = load_room_conf(args.room / "room.conf")
        print(format_author_invariants(args.room, conf))
    except (RoomConfError, WorkflowError, OSError) as exc:
        return _refuse("invariants", exc)
    return 0


def _run_wave_check(args) -> int:
    from .domain import DomainError
    from .workflow import WorkflowError, check_wave

    try:
        conf = load_room_conf(args.room / "room.conf")
        report = check_wave(args.room, conf)
    except (RoomConfError, DomainError, WorkflowError, OSError) as exc:
        return _refuse("wave-check", exc)
    for issue in report.depth_issues:
        print(f"depth: {issue}")
    for rel, parts in sorted(report.thin_parts.items()):
        print(f"parts for {rel}:")
        for heading, words in parts:
            print(f"  {words:6,}  {heading}")
    for issue in report.derivation_issues:
        print(f"derivation: {issue}")
    for document_type, paths in sorted(report.label_issues.items()):
        print(f"label: {document_type!r} is not on the classifier's list — {len(paths)} document(s)")
        for path in paths:
            print(f"  {path}")
    if report.clean:
        print("wave-check: clean")
        return 0
    return 1


def _run_wave_consolidate(args) -> int:
    from .answer_key import AnswerKeyError
    from .domain import DomainError
    from .workflow import WorkflowError, consolidate_wave

    try:
        conf = load_room_conf(args.room / "room.conf")
        summary = consolidate_wave(args.room, conf)
    except (RoomConfError, SchemaError, DomainError, AnswerKeyError, WorkflowError, OSError) as exc:
        return _refuse("wave-consolidate", exc)
    line = (
        f"{conf.get('ROOM_CODENAME')} — consolidated {summary.incoming_files} incoming file(s): "
        f"{summary.total_findings} findings ({len(summary.new_findings)} new), "
        f"{summary.total_labels} labels; findings.md regenerated."
    )
    if summary.carriers_updated_to is not None:
        line += f" Updated EXPECTED_KDP_CARRIERS={summary.carriers_updated_to} in room.conf."
    print(line)
    return 0


def _run_twin(args) -> int:
    from .twin import TwinError, build_flagged_tree

    try:
        conf, findings, distractors = _load_room(args.room)
        report = build_flagged_tree(args.room, conf, findings, distractors)
    except (RoomConfError, SchemaError, TwinError, OSError) as exc:
        return _refuse("twin", exc)
    print(report)
    return 0


def _run_record_audit(args) -> int:
    import yaml

    from .workflow import WorkflowError, record_audit_verdicts

    try:
        conf = load_room_conf(args.room / "room.conf")
        verdicts = []
        if args.from_yaml is not None:
            raw = yaml.safe_load(args.from_yaml.read_text(encoding="utf-8"))
            rows = raw.get("verdicts") if isinstance(raw, dict) else raw
            if not isinstance(rows, list):
                raise WorkflowError(f"{args.from_yaml}: expected a list or mapping with 'verdicts'")
            for row in rows:
                if not isinstance(row, dict):
                    raise WorkflowError(f"{args.from_yaml}: each verdict must be a mapping")
                fid = row.get("id")
                verdict_val = row.get("discoverable_from_blind", row.get("verdict"))
                if isinstance(verdict_val, bool):
                    reachable = verdict_val
                elif str(verdict_val).strip().lower() in ("reachable", "true"):
                    reachable = True
                elif str(verdict_val).strip().lower() in ("not reachable", "not-reachable", "false"):
                    reachable = False
                else:
                    raise WorkflowError(f"{fid}: unrecognised verdict {verdict_val!r}")
                note = str(row.get("audit_note") or row.get("note") or "")
                verdicts.append((str(fid), reachable, note))
        elif args.finding_id:
            if args.verdict is None or not args.note:
                raise WorkflowError("--id requires both --verdict and --note")
            verdicts.append((args.finding_id, args.verdict == "reachable", args.note))
        else:
            raise WorkflowError("pass --id/--verdict/--note or --from-yaml")
        count = record_audit_verdicts(args.room, conf, verdicts)
    except (RoomConfError, SchemaError, WorkflowError, OSError, yaml.YAMLError) as exc:
        return _refuse("record-audit", exc)
    print(f"{conf.get('ROOM_CODENAME')} — recorded {count} audit verdict(s) and regenerated findings.md.")
    return 0


def _run_findings_check(args) -> int:
    from .domain import DomainError
    from .workflow import WorkflowError, check_findings_registry

    try:
        conf = load_room_conf(args.room / "room.conf")
        errors, carriers = check_findings_registry(
            args.room, conf, sync_carriers=args.sync_carriers
        )
    except (RoomConfError, SchemaError, DomainError, WorkflowError, OSError) as exc:
        return _refuse("findings-check", exc)
    if errors:
        for err in errors:
            print(f"findings-check: {err}", file=sys.stderr)
        return 1
    suffix = " (EXPECTED_KDP_CARRIERS synced in room.conf)" if args.sync_carriers else ""
    print(
        f"{conf.get('ROOM_CODENAME')} — findings registry valid "
        f"({carriers} markdown evidence carrier(s)){suffix}; findings.md regenerated."
    )
    return 0


def _run_subset(args) -> int:
    from .subset import SubsetError, build_subset

    try:
        conf, findings, distractors = _load_room(args.room)
        blind_total = conf.get_int("BLIND_TOTAL")
        subset_total = (
            args.total if args.total is not None else min(blind_total, max(50, blind_total // 2))
        )
        out = args.out if args.out.is_absolute() else args.room / args.out
        report = build_subset(
            args.room, conf, findings, subset_total, out, distractors=distractors
        )
    except (RoomConfError, SchemaError, SubsetError, OSError) as exc:
        return _refuse("subset", exc)
    print(report)
    if not report.complete:
        for err in report.errors:
            print(f"synthvdr subset: {err}", file=sys.stderr)
        return 1
    if report.total == blind_total:
        print(
            f"NOTE: {args.out}/ is a full copy of the room ({blind_total} documents) — the room "
            "is at or below the floor for a genuinely bounded subset."
        )
    return 0


def _run_render_docx(args) -> int:
    from .render.docx import RenderUnavailable, render_tree_docx

    try:
        conf = load_room_conf(args.room / "room.conf")
        blind_rel = conf.get_relative_path("BLIND_TREE").rstrip("/")
        written = render_tree_docx(args.room / blind_rel, args.room / f"{blind_rel}-docx")
    except (RoomConfError, RenderUnavailable, OSError) as exc:
        return _refuse("render-docx", exc)
    print(f"wrote {written} DOCX file(s) to {blind_rel}-docx")
    return 0


def _run_write_scanned(args) -> int:
    from .render.docx import default_scanned_count, write_scanned_csv

    try:
        conf, findings, _ = _load_room(args.room)
        key_root = args.room / conf.get_relative_path("KEY_ROOT")
        count = args.count if args.count is not None else default_scanned_count(findings)
        slots = write_scanned_csv(findings, count, key_root / "scanned.csv")
    except (RoomConfError, SchemaError, OSError) as exc:
        return _refuse("write-scanned", exc)
    print(f"{len(slots)} document(s) will render as scans:")
    for slot in slots:
        print(f"  {slot}")
    return 0


def _run_version_check(args) -> int:
    from .version_guard import VersionMismatchError, check_plugin_version

    try:
        version = check_plugin_version(
            expected_version=args.expected,
            plugin_root=args.plugin_dir,
        )
    except VersionMismatchError as exc:
        return _refuse("version-check", exc)
    print(f"synthvdr {version} — plugin and package versions match.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="synthvdr", description="synth-vdr tools.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    answerkey_parser = subparsers.add_parser(
        "answerkey",
        help="Write _key/answer-key.jsonl from _key/labels.yaml and the "
        "domain pack's classifier vocabulary.",
    )
    answerkey_parser.add_argument("--room", type=Path, default=Path("."))
    answerkey_parser.add_argument(
        "--vocabulary",
        type=Path,
        default=None,
        help="File of legitimate document-type names, one per line — the "
        "classifier's own list; labels outside it are refused. Defaults to "
        "<KEY_ROOT>/classifier-vocab.txt when the room has one.",
    )

    score_parser = subparsers.add_parser(
        "score", help="Score a tool's output against the room's answer key."
    )
    score_parser.add_argument("tool_output", type=Path)
    score_parser.add_argument("--room", type=Path, default=Path("."))
    score_parser.add_argument("--baseline", type=Path, default=None)

    classify_parser = subparsers.add_parser(
        "score-classification",
        help="Score a tool's classification output against "
        "_key/answer-key.jsonl — document type, primary pile, the "
        "not-sure count and a confusion table.",
    )
    classify_parser.add_argument("tool_output", type=Path)
    classify_parser.add_argument("--room", type=Path, default=Path("."))
    classify_parser.add_argument(
        "--key",
        type=Path,
        default=None,
        help="Score against this answer key instead of the room's own — "
        "e.g. corrupted/answer-key.jsonl for a run over the corrupted twin.",
    )

    corrupt_parser = subparsers.add_parser(
        "corrupt",
        help="Write corrupted/ — a deliberately dirtied twin of the blind "
        "tree with a rewritten answer key, for eval runs that should not "
        "be scored against a suspiciously clean room.",
    )
    corrupt_parser.add_argument("--room", type=Path, default=Path("."))
    corrupt_parser.add_argument("--seed", type=int, default=1)
    corrupt_parser.add_argument(
        "--profile",
        default="light",
        help="Corruption intensity: 'light' (a well-run modern deal) or "
        "'heavy' (the messy carve-out room).",
    )
    corrupt_parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Where to write the twin (default: corrupted/ at the room root). "
        "The default is one fixed name, so pass one directory per profile — "
        "corrupted-light/, corrupted-heavy/ — to keep both twins of a room. "
        "Deleted and rebuilt on every run; refused if it is or touches a "
        "configured tree or the room root.",
    )

    manifest_parser = subparsers.add_parser(
        "manifest",
        help="Write _key/manifest.json — the room's content hash, which is "
        "what makes a scored run's provenance checkable.",
    )
    manifest_parser.add_argument("--room", type=Path, default=Path("."))
    manifest_parser.add_argument(
        "--built",
        default=None,
        help="Build date to record (default: today). Pass one to make the "
        "manifest reproducible.",
    )

    pages_parser = subparsers.add_parser(
        "pages",
        help="Long rooms: rendered page counts per length band (after the PDF render), or "
        "with --estimate the scan trees' size (before it).",
    )
    pages_parser.add_argument("--room", type=Path, default=Path("."))
    pages_parser.add_argument("--estimate", action="store_true")

    legora_parser = subparsers.add_parser(
        "import-legora-review",
        help="Turn a Legora review (Markdown or Word) into a tool output `score` reads: "
        "paths mapped back onto the room, checked against the uploaded cut, provenance "
        "stamped only when every path resolves.",
    )
    legora_parser.add_argument("report", type=Path)
    legora_parser.add_argument("--room", type=Path, default=Path("."))
    legora_parser.add_argument("--out", type=Path, required=True)
    legora_parser.add_argument(
        "--cut",
        default=None,
        help="The folder uploaded to Legora, relative to the room — data-room, subset, "
        "data-room-pdf or data-room-docx (default: BLIND_TREE).",
    )
    legora_parser.add_argument(
        "--tool",
        default=None,
        help="The tool name to record, e.g. legora/claude-opus-5-5, when the report says "
        "the model is not known.",
    )
    legora_parser.add_argument(
        "--drop-unknown",
        action="store_true",
        help="Import even if the report names paths the cut does not hold: drop and list "
        "them, and leave room_hash empty so the scorecard says UNVERIFIED.",
    )
    legora_parser.add_argument(
        "--allow-wide-issues",
        action="store_true",
        help="Import an issue citing more than 20 documents, which is otherwise refused as "
        "most likely a list of paths read as part of it.",
    )

    export_parser = subparsers.add_parser(
        "export-key",
        help="Write a fresh folder holding a room's answer key for a Legora explain "
        "project: findings.md, distractors.md and the flagged copies of every evidence "
        "and distractor document.",
    )
    export_parser.add_argument("--room", type=Path, default=Path("."))
    export_parser.add_argument("--out", type=Path, required=True)

    wave_select_parser = subparsers.add_parser(
        "wave-select",
        help="Select the next wave's author batches from disk state (short or long mode), "
        "splitting Opus/Sonnet batches cleanly at load-bearing boundaries and seeding "
        "derived contracts in long mode.",
    )
    wave_select_parser.add_argument("--room", type=Path, default=Path("."))
    wave_select_parser.add_argument(
        "--figure-home",
        action="append",
        default=[],
        help="Additional rel_path whose canonical fact-sheet figure should be authored early (repeatable).",
    )
    wave_select_parser.add_argument("--budget", type=int, default=40_000)
    wave_select_parser.add_argument("--batch-size", type=int, default=45)
    wave_select_parser.add_argument("--max-batches", type=int, default=5)
    wave_select_parser.add_argument("--no-seed", action="store_true")

    invariants_parser = subparsers.add_parser(
        "invariants",
        help="Print the room-level invariants block to paste into every vdr-author prompt.",
    )
    invariants_parser.add_argument("--room", type=Path, default=Path("."))

    wave_check_parser = subparsers.add_parser(
        "wave-check",
        help="Run post-wave author checks: depth floors (with long-mode part counts), "
        "house-form derivations, and eval-room classifier label vocabulary.",
    )
    wave_check_parser.add_argument("--room", type=Path, default=Path("."))

    wave_consolidate_parser = subparsers.add_parser(
        "wave-consolidate",
        help="Consolidate _key/incoming/*.yaml into findings.yaml, labels.yaml, "
        "build-status.md, EXPECTED_KDP_CARRIERS in room.conf, and findings.md.",
    )
    wave_consolidate_parser.add_argument("--room", type=Path, default=Path("."))

    twin_parser = subparsers.add_parser(
        "twin",
        help="Derive _key/flagged/ from the blind tree and findings.yaml.",
    )
    twin_parser.add_argument("--room", type=Path, default=Path("."))

    record_audit_parser = subparsers.add_parser(
        "record-audit",
        help="Record vdr-auditor discoverability verdicts in findings.yaml and regenerate findings.md.",
    )
    record_audit_parser.add_argument("--room", type=Path, default=Path("."))
    record_audit_parser.add_argument("--id", dest="finding_id", default=None)
    record_audit_parser.add_argument(
        "--verdict", choices=("reachable", "not-reachable"), default=None
    )
    record_audit_parser.add_argument("--note", default=None)
    record_audit_parser.add_argument("--from-yaml", type=Path, default=None)

    findings_check_parser = subparsers.add_parser(
        "findings-check",
        help="Validate _key/findings.yaml and _key/distractors.yaml, check section placement, "
        "house-form exclusions and EXPECTED_KDP_CARRIERS, and regenerate findings.md.",
    )
    findings_check_parser.add_argument("--room", type=Path, default=Path("."))
    findings_check_parser.add_argument(
        "--sync-carriers",
        action="store_true",
        help="Update EXPECTED_KDP_CARRIERS in room.conf to the exact markdown evidence count.",
    )

    subset_parser = subparsers.add_parser(
        "subset",
        help="Build the deterministic bounded subset reproducing every finding with its full trail.",
    )
    subset_parser.add_argument("--room", type=Path, default=Path("."))
    subset_parser.add_argument("--total", type=int, default=None)
    subset_parser.add_argument("--out", type=Path, default=Path("subset"))

    render_docx_parser = subparsers.add_parser(
        "render-docx",
        help="Render the blind tree to <BLIND_TREE>-docx/.",
    )
    render_docx_parser.add_argument("--room", type=Path, default=Path("."))

    write_scanned_parser = subparsers.add_parser(
        "write-scanned",
        help="Write _key/scanned.csv choosing evidence documents for scanned PDF rendering.",
    )
    write_scanned_parser.add_argument("--room", type=Path, default=Path("."))
    write_scanned_parser.add_argument("--count", type=int, default=None)

    version_check_parser = subparsers.add_parser(
        "version-check",
        help="Verify that the installed synthvdr package version matches the Claude Code plugin.",
    )
    version_check_parser.add_argument("--expected", default=None)
    version_check_parser.add_argument("--plugin-dir", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.command != "version-check":
        from .version_guard import VersionMismatchError, check_plugin_version

        try:
            check_plugin_version()
        except VersionMismatchError as exc:
            return _refuse(args.command, exc)

    dispatch = {
        "answerkey": _run_answerkey,
        "score": _run_score,
        "score-classification": _run_score_classification,
        "corrupt": _run_corrupt,
        "manifest": _run_manifest,
        "pages": _run_pages,
        "import-legora-review": _run_import_legora_review,
        "export-key": _run_export_key,
        "wave-select": _run_wave_select,
        "invariants": _run_invariants,
        "wave-check": _run_wave_check,
        "wave-consolidate": _run_wave_consolidate,
        "twin": _run_twin,
        "record-audit": _run_record_audit,
        "findings-check": _run_findings_check,
        "subset": _run_subset,
        "render-docx": _run_render_docx,
        "write-scanned": _run_write_scanned,
        "version-check": _run_version_check,
    }
    handler = dispatch.get(args.command)
    if handler is not None:
        return handler(args)
    parser.error(f"unknown command {args.command!r}")  # pragma: no cover - argparse exits first
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
