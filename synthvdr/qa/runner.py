"""The gate runner.

A gate whose inputs are absent must SKIP loudly. Silence is indistinguishable
from a pass, and that silence has already hidden real defects for two phases of
a previous build. --strict turns every skip into a hard failure.

Two further disciplines are enforced here, once, rather than left to
individual gates:

  - An empty gate list is refused, not reported as a clean pass. That is the
    same silence-as-pass failure this module exists to eliminate, one level
    up: not one gate skipping quietly, but zero gates ever having run.
  - Every gate's `detail` prints as exactly one line, regardless of what it
    contains. Embedded newlines are collapsed to spaces here so the
    one-line-per-gate invariant holds no matter what any of the twenty-two
    gates puts in `detail` — a leak sweep naming several offending paths at
    once should not be able to break the transcript just by joining them
    with newlines.

WARN is informational and never affects the exit code, but IS counted in the
summary line, so a warn-only run cannot be misread as one where nothing was
worth mentioning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..domain import DomainPack, domain_root_for_room, load_domain
from ..lengths import Lengths, load_lengths
from ..roomconf import room_files
from ..slots import Slot, read_anchors_csv, read_slot_manifest
from ..text import strip_annotation, wordcount as count_words

PASS, FAIL, SKIP, WARN = "PASS", "FAIL", "SKIP", "WARN"


@dataclass(frozen=True)
class GateResult:
    number: str
    name: str
    status: str
    detail: str = ""


def ok(number: str, name: str, detail: str = "") -> GateResult:
    return GateResult(number, name, PASS, detail)


def fail(number: str, name: str, detail: str) -> GateResult:
    return GateResult(number, name, FAIL, detail)


def skip(number: str, name: str, reason: str) -> GateResult:
    return GateResult(number, name, SKIP, reason)


DETAIL_LIMIT = 5


def truncated(items, sep: str = "; ", limit: int = DETAIL_LIMIT) -> str:
    """Join up to `limit` items, naming how many more were cut.

    A silently truncated list reads identically whether six things went
    wrong or sixty — the missing count is itself information a human
    triaging a FAIL needs, not decoration. It is what tells them whether
    they are looking at a typo or at a wave that went wrong wholesale.

    Lives here, beside fail/ok/skip, because it is part of the same
    gate-authoring vocabulary and every gate module already imports from
    this one. It was previously private to qa/leakage.py, which is how
    thirteen sites in four other gate modules came to hand-roll a join over
    a bare five-item slice instead — each of them reporting five problems in
    a way that could not be told from there being exactly five. The spelling
    of that anti-pattern is deliberately not written out here, because
    test_no_gate_hand_rolls_a_truncated_list greps for it.
    """
    shown = sep.join(items[:limit])
    remaining = len(items) - limit
    if remaining > 0:
        shown += f" (+{remaining} more)"
    return shown


def warn(number: str, name: str, detail: str) -> GateResult:
    return GateResult(number, name, WARN, detail)


@dataclass
class GateContext:
    room: Path
    conf: object
    findings: object
    distractors: list
    strict: bool = False
    mid_build: bool = False
    _blind_files_cache: Optional[List[Path]] = field(default=None, init=False, repr=False)
    _text_cache: Dict[Path, Tuple[str, bool]] = field(default_factory=dict, init=False, repr=False)
    _lower_cache: Dict[Path, str] = field(default_factory=dict, init=False, repr=False)
    _wordcount_cache: Dict[Tuple[Path, str], int] = field(default_factory=dict, init=False, repr=False)
    _blind_md_texts_cache: Optional[Dict[str, str]] = field(default=None, init=False, repr=False)
    _domain_cache: Optional[DomainPack] = field(default=None, init=False, repr=False)
    _lengths_cache: Optional[Lengths] = field(default=None, init=False, repr=False)
    _anchors_tiers_cache: Optional[Dict[str, str]] = field(default=None, init=False, repr=False)
    _anchors_slots_cache: Optional[List[Slot]] = field(default=None, init=False, repr=False)

    @property
    def blind_root(self) -> Path:
        return self.room / self.conf.get("BLIND_TREE")

    @property
    def flagged_root(self) -> Path:
        return self.room / self.conf.get("FLAGGED_TREE")

    @property
    def key_root(self) -> Path:
        return self.room / self.conf.get("KEY_ROOT")

    def invalidate_cache(self) -> None:
        """Drop all cached walks, file reads, and metadata."""
        self._blind_files_cache = None
        self._text_cache.clear()
        self._lower_cache.clear()
        self._wordcount_cache.clear()
        self._blind_md_texts_cache = None
        self._domain_cache = None
        self._lengths_cache = None
        self._anchors_tiers_cache = None
        self._anchors_slots_cache = None

    def blind_files(self) -> List[Path]:
        """Every file under BLIND_TREE but Finder's .DS_Store
        (roomconf.FINDER_LITTER), unfiltered by suffix.

        Cached for the life of the context so running all twenty-two gates
        walks BLIND_TREE once rather than fourteen times. Returns a shallow
        list copy so callers cannot mutate the cache.

        Suffix filtering is the CALLER's job, not this method's — different
        gates care about different suffixes, and the leak sweeps (gates 3, 4,
        12 and 14) deliberately take every file, since a leak can sit in any
        of them. The flagged tree is the one to filter: its root holds
        synthvdr.twin.MARKER_NAME (suffix ''), so a gate walking FLAGGED_TREE
        with this same `rglob("*") if p.is_file()` shape must keep the filter
        gate 2 applies, or it counts the marker as a document.
        """
        if self._blind_files_cache is None:
            if not self.blind_root.is_dir():
                self._blind_files_cache = []
            else:
                self._blind_files_cache = room_files(self.blind_root)
        return list(self._blind_files_cache)

    def read_text_lossy(self, path: Path) -> Tuple[str, bool]:
        """Read `path` as UTF-8, falling back to errors='replace', cached on
        this context. Returns `(text, needed_fallback)` and still raises
        `OSError` if the file cannot be opened."""
        cached = self._text_cache.get(path)
        if cached is not None:
            return cached
        try:
            result = (path.read_text(encoding="utf-8"), False)
        except UnicodeDecodeError:
            result = (path.read_text(encoding="utf-8", errors="replace"), True)
        self._text_cache[path] = result
        return result

    def read_text(self, path: Path) -> str:
        """Read `path` strictly as UTF-8, reusing the shared cache whenever
        it was already decoded cleanly."""
        cached = self._text_cache.get(path)
        if cached is not None and not cached[1]:
            return cached[0]
        text = path.read_text(encoding="utf-8")
        self._text_cache[path] = (text, False)
        return text

    def read_text_lower(self, path: Path) -> str:
        """Cached `text.lower()` for `path` (decoded via `read_text_lossy`)."""
        lowered = self._lower_cache.get(path)
        if lowered is None:
            text, _ = self.read_text_lossy(path)
            lowered = text.lower()
            self._lower_cache[path] = lowered
        return lowered

    def doc_wordcount(self, path: Path, flag_string: str) -> int:
        """Cached `wordcount(strip_annotation(text, flag_string))` for `path`,
        shared across Gate 10 (depth lint) and Gate 21 (repetition)."""
        key = (path, flag_string)
        cached = self._wordcount_cache.get(key)
        if cached is None:
            cached = count_words(strip_annotation(self.read_text(path), flag_string))
            self._wordcount_cache[key] = cached
        return cached

    def blind_md_texts(self) -> Dict[str, str]:
        """Cached `{rel_posix: text}` for every `.md` file under BLIND_TREE."""
        if self._blind_md_texts_cache is None:
            self._blind_md_texts_cache = {
                p.relative_to(self.blind_root).as_posix(): self.read_text(p)
                for p in self.blind_files()
                if p.suffix == ".md"
            }
        return dict(self._blind_md_texts_cache)

    def domain(self) -> DomainPack:
        """Cached domain pack selected by `room.conf`'s optional `DOMAIN_PACK`."""
        if self._domain_cache is None:
            self._domain_cache = load_domain(domain_root_for_room(self.conf))
        return self._domain_cache

    def lengths(self) -> Lengths:
        """Cached length bands for the room's domain pack."""
        if self._lengths_cache is None:
            self._lengths_cache = load_lengths(domain_root_for_room(self.conf), self.domain())
        return self._lengths_cache

    def anchors_tiers(self) -> Optional[Dict[str, str]]:
        """Cached `slot_id -> tier` from `_key/anchors.csv`, or None if absent."""
        anchors = self.key_root / "anchors.csv"
        if not anchors.is_file():
            return None
        if self._anchors_tiers_cache is None:
            self._anchors_tiers_cache = read_anchors_csv(anchors)
        return self._anchors_tiers_cache

    def anchors_slots(self) -> Optional[List[Slot]]:
        """Cached slot manifest from `_key/anchors.csv`, or None if absent."""
        anchors = self.key_root / "anchors.csv"
        if not anchors.is_file():
            return None
        if self._anchors_slots_cache is None:
            self._anchors_slots_cache = read_slot_manifest(anchors)
        return self._anchors_slots_cache


def _one_line(text: str) -> str:
    """Collapse all whitespace, including embedded newlines, to single spaces.

    Applied once, here, at print time, so the one-line-per-gate invariant
    holds regardless of what any gate returns in `detail` — gate authors are
    not required to remember to sanitise their own output.
    """
    return " ".join(text.split())


def run_gates(ctx, gates: List[Callable]) -> int:
    # Materialise before anything reads the sequence twice. The guard below
    # and the summary line further down both need a length, and a lazy
    # sequence gives neither: `not gates` is False for ANY generator, empty
    # or not, so an empty one walks straight past the one guard whose whole
    # job is to refuse "zero gates registered" — the silence-as-pass shape
    # this runner exists to eliminate — and `len(gates)` is then a
    # TypeError. The non-empty case is the worse of the two in practice:
    # every gate runs and prints, and the summary line and the exit code
    # are what go missing, so the caller gets a full-looking transcript and
    # a traceback instead of a verdict. Callers assemble gate lists with
    # comprehensions and filters, so being handed a generator expression is
    # an ordinary slip.
    gates = list(gates)
    if not gates:
        print("FAIL — no gates were run: an empty gate list is refused, never reported as a pass")
        return 1

    failures = skips = warns = 0
    for gate in gates:
        try:
            result = gate(ctx)
        except Exception as exc:  # a crashing gate is a failing gate, never a silent one
            name = getattr(gate, "__name__", "gate")
            result = fail("?", name, f"gate raised {type(exc).__name__}: {exc}")
        line = f"{result.status} {result.number} — {result.name}"
        if result.detail:
            line += f": {_one_line(result.detail)}"
        print(line)
        if result.status == FAIL:
            failures += 1
        elif result.status == SKIP:
            skips += 1
        elif result.status == WARN:
            warns += 1

    print()
    summary = f"{len(gates)} gates run, {failures} failed, {skips} skipped, {warns} warned"
    if failures == 0 and skips == 0:
        summary += " — no hard failures"
    elif failures == 0 and skips * 2 > len(gates):
        # Final review, F4: a majority of gates skipping is not itself a
        # failure in non-strict mode (that is the whole point of SKIP
        # discipline — an honest "we did not check this" rather than a
        # silent pass), but "0 failed" leading the line reads as a clean
        # room to a skimming newcomer even when most of what would have
        # caught a real defect never ran at all (e.g. 15 of 17 gates
        # skipped on a directory that is not a built room). Made
        # unmistakable here, in the one place every caller sees it,
        # rather than only in --strict, which does not run by default.
        summary += (
            f" — MOST GATES SKIPPED ({skips}/{len(gates)}): this run does not verify "
            "the room; re-run with --strict before trusting it"
        )
    print(summary)
    if skips and getattr(ctx, "strict", False):
        print("strict mode: skipped gates count as failures")
        return 1
    return 1 if failures else 0
