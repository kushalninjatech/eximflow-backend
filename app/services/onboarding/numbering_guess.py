"""Guess a numbering series from the document numbers a company printed (ADR 0724, #689).

Pure: no I/O. `EXP/25-26/118`, `EXP/25-26/119`, `EXP/25-26/121` read as the template
`EXP/{fy}/{seq:3}` that resets every fiscal year, next value 122. Only two period forms are
recognised (`25-26` and a four-digit year); anything else stays literal text, and a template is
proposed only when at least three different numbers share it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.core.constants import NumberingReset
from app.core.numbering import validate_template

MIN_NUMBERS: Final = 3
MAX_TEMPLATE: Final = 80  # `numbering_series.template`

_FY = re.compile(r"(?<!\d)(\d{2})-(\d{2})(?!\d)")
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_LAST_RUN = re.compile(r"(\d+)(?!.*\d)", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Guess:
    template: str
    reset: NumberingReset
    next_value: int


@dataclass(frozen=True, slots=True)
class _Parsed:
    shape: str  # the template without the sequence width
    prefix: str
    suffix: str
    reset: NumberingReset
    period: int  # sorts periods; 0 without one
    digits: str


def _century(yy: int) -> int:
    """A two-digit year as a sortable year: 70-99 are 19xx, 00-69 are 20xx (`99-00` < `00-01`)."""
    return 1900 + yy if yy >= 70 else 2000 + yy


def _parse(number: str) -> _Parsed | None:
    text = number.strip()
    if "{" in text or "}" in text:
        return None
    match = _LAST_RUN.search(text)
    if match is None:
        return None
    prefix, suffix, digits = text[: match.start()], text[match.end() :], match.group(1)
    reset, period = NumberingReset.NEVER, 0
    fy = next(
        (m for m in _FY.finditer(prefix) if (int(m.group(1)) + 1) % 100 == int(m.group(2))), None
    )
    if fy is not None:
        prefix = f"{prefix[: fy.start()]}{{fy}}{prefix[fy.end() :]}"
        reset, period = NumberingReset.FISCAL_YEAR, _century(int(fy.group(1)))
    elif (year := _YEAR.search(prefix)) is not None:
        prefix = f"{prefix[: year.start()]}{{yyyy}}{prefix[year.end() :]}"
        reset, period = NumberingReset.CALENDAR_YEAR, int(year.group(1))
    return _Parsed(f"{prefix}\0{suffix}", prefix, suffix, reset, period, digits)


def _width(digits: Sequence[str]) -> int:
    widths = {len(d) for d in digits}
    if len(widths) == 1:
        return widths.pop()
    # Mixed widths: zero padding shows in the longest, otherwise the numbers are not padded.
    return max(widths) if any(d.startswith("0") and len(d) > 1 for d in digits) else 1


def guess(numbers: Sequence[str]) -> Guess | None:
    """The series the numbers follow, or None when fewer than three different numbers share a
    template or two templates are equally common."""
    parsed = [p for n in dict.fromkeys(x.strip() for x in numbers) if (p := _parse(n))]
    shapes = Counter(p.shape for p in parsed)
    if not shapes:
        return None
    ranked = shapes.most_common(2)
    if ranked[0][1] < MIN_NUMBERS or (len(ranked) > 1 and ranked[1][1] == ranked[0][1]):
        return None
    same = [p for p in parsed if p.shape == ranked[0][0]]
    width = _width([p.digits for p in same])
    if not 1 <= width <= 9 or any(len(p.digits) > 9 for p in same):
        return None
    template = f"{same[0].prefix}{{seq:{width}}}{same[0].suffix}"
    if len(template) > MAX_TEMPLATE:
        return None
    try:
        validate_template(template)
    except ValueError:
        return None
    latest = max(p.period for p in same)
    next_value = max(int(p.digits) for p in same if p.period == latest) + 1
    return Guess(template, same[0].reset, next_value)


def fits(template: str, number: str) -> bool:
    """Whether `number` reads as `template` (a template `guess` returned)."""
    parsed = _parse(number.strip())
    return parsed is not None and parsed.shape == re.sub(r"\{seq:\d\}", "\0", template)
