"""Shared text-measurement and annotation helpers.

Lives at the top level rather than inside `synthvdr.qa.depth` so non-QA
modules (`pagereport`, `houseforms`, `workflow`) can count words, split
anatomy parts, and detect placeholder markers without importing `synthvdr.qa`
(whose `__init__.py` pulls in the entire gate suite).

METRIC CAVEATS for `wordcount()`, which any band quoted against it must state:
  1. Markdown table pipes tokenise as words, so table-heavy documents read
     15-25% longer than their prose.
  2. CJK characters are counted at half weight, not as a single token, so
     Japanese and Chinese documents are not systematically under-counted.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .twin import split_twin

# Literal phrases and bracketed-instruction prefixes that read as a
# placeholder regardless of case. A closed list, not a regex — see
# `synthvdr/qa/depth.py` for why bracketed defined terms like "[BUYER]"
# must not match.
PLACEHOLDER_TOKENS = (
    "lorem ipsum",
    "todo",
    "tbd",
    "xxx",
    "fixme",
    "placeholder",
    "[insert",
    "[draft",
    "[tbc",
    "[tba",
)

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_PART_HEADING = re.compile(r"^##(?!#)[ \t]+(.+?)[ \t]*$")
PREAMBLE = "(before the first part)"


def wordcount(text: str) -> int:
    """Whitespace-token word count with CJK characters weighted at 0.5.

    Fast-paths pure ASCII and non-CJK Unicode prose (e.g. UK/EU contracts
    containing `£`, `€`, `—`, or curly quotes) so `_CJK.findall` and
    `_CJK.sub` only run when a CJK character is actually present.
    """
    if text.isascii() or _CJK.search(text) is None:
        return len(text.split())
    cjk = len(_CJK.findall(text))
    non_cjk = _CJK.sub(" ", text)
    return len(non_cjk.split()) + cjk // 2


def strip_annotation(text: str, flag_string: str) -> str:
    """`text` without a trailing annotation block, split where the twin
    builder splits it."""
    return split_twin(text, flag_string)[0]


def placeholder_hit(text: str) -> Optional[str]:
    """The first placeholder marker in `text`, or None if there is none."""
    lowered = text.lower()
    return next((token for token in PLACEHOLDER_TOKENS if token in lowered), None)


def part_counts(text: str) -> List[Tuple[str, int]]:
    """Words under each level-2 (`## `) heading, in order.

    A long-form agreement's anatomy parts are its level-2 headings (see
    `agents/vdr-author.md`), so this is what a shortfall re-dispatch quotes:
    which parts are thin, not just the total. Text before the first part is
    reported as PREAMBLE when it has any words.
    """
    parts: List[Tuple[str, List[str]]] = [(PREAMBLE, [])]
    for line in text.splitlines():
        match = _PART_HEADING.match(line)
        if match:
            parts.append((match.group(1), []))
        else:
            parts[-1][1].append(line)
    counted = [(heading, wordcount("\n".join(lines))) for heading, lines in parts]
    return [(h, n) for h, n in counted if not (h == PREAMBLE and n == 0)]
