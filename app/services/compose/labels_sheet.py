"""Package labels from a packing list (ADR 0360). Pure: no database, no rendering.

`build_labels` expands the packing list's package ranges (1-20 of line 1, 21-30 of line 2 ...)
into one label per package, or one per pallet, honouring an optional package range, and refuses
more than `MAX_LABELS` labels before it expands anything. `paginate` lays labels on sheets.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from app.services.compose.context import LabelSnap, LineSnap, PackageSnap

MAX_LABELS: Final = 2_000
_MILLI = Decimal("0.001")
_PART = re.compile(r"^\s*(\d{1,9})\s*(?:-\s*(\d{1,9}))?\s*$")


class LabelsError(ValueError):
    """The request can't be turned into labels. `code` is the API error code."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def parse_range(text: str) -> list[tuple[int, int]]:
    """ "1-20,25,30-35" as merged, ordered (first, last) intervals. Anything else (empty parts,
    zero, a descending range, letters) is `package_range_invalid`."""
    intervals: list[tuple[int, int]] = []
    for part in text.split(","):
        match = _PART.match(part)
        if match is None:
            raise LabelsError("package_range_invalid", range=text)
        first = int(match.group(1))
        last = int(match.group(2)) if match.group(2) is not None else first
        if first < 1 or last < first:
            raise LabelsError("package_range_invalid", range=text)
        intervals.append((first, last))
    merged: list[tuple[int, int]] = []
    for first, last in sorted(intervals):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def format_numbers(numbers: Sequence[tuple[int, int]]) -> str:
    """Intervals as people write them: "1-5, 9"."""
    merged: list[tuple[int, int]] = []
    for first, last in sorted(numbers):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in merged)


@dataclass(frozen=True)
class _Segment:
    """Packages first..last of one packing-list row that the request selected."""

    row: PackageSnap
    first: int
    last: int

    @property
    def count(self) -> int:
        return self.last - self.first + 1


def _segments(
    packages: Sequence[PackageSnap], selection: list[tuple[int, int]] | None
) -> list[_Segment]:
    out: list[_Segment] = []
    for row in sorted(packages, key=lambda p: (p.package_from, p.package_to)):
        wanted = selection if selection is not None else [(row.package_from, row.package_to)]
        for first, last in wanted:
            lo, hi = max(first, row.package_from), min(last, row.package_to)
            if lo <= hi:
                out.append(_Segment(row, lo, hi))
    return out


def _each(total: Decimal | None, count: int) -> Decimal | None:
    """A row's total weight spread over its packages."""
    if total is None or count < 1:
        return None
    return (total / count).quantize(_MILLI)


def _sum(values: Sequence[Decimal | None]) -> Decimal | None:
    """The sum, or None when any part is unknown (a partial weight would understate)."""
    if not values or any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), Decimal(0))


def _distinct(values: Sequence[str | None]) -> str | None:
    seen = list(dict.fromkeys(v.strip() for v in values if v and v.strip()))
    return "; ".join(seen) if seen else None


def _dg_line(line: LineSnap | None) -> str | None:
    if line is None or line.dg is None:
        return None
    un = line.dg.un_number.strip().upper().removeprefix("UN").strip()
    return f"UN{un} {line.dg.proper_shipping_name} CLASS {line.dg.imdg_class}"


def _marks(row: PackageSnap, line: LineSnap | None, packing_marks: str | None) -> str | None:
    """A row's own marks, else the line's, else the packing list's (the row's marks already fall
    back to the packing list's, so equality with it means the row set none)."""
    if row.marks and row.marks != packing_marks:
        return row.marks
    return (line.marks if line else None) or row.marks or packing_marks


def _label(
    segments: Sequence[_Segment],
    *,
    lines: dict[int, LineSnap],
    total: int,
    packing_marks: str | None,
    pallet_no: str | None,
) -> LabelSnap:
    """One label for the segments (one package, or a pallet's packages)."""
    by_line = [lines.get(s.row.line_no) if s.row.line_no is not None else None for s in segments]
    dg = [_dg_line(line) for line in by_line]
    count = sum(s.count for s in segments)
    if pallet_no is None:
        weight_net = _each(segments[0].row.net_weight_kg, segments[0].row.count)
        weight_gross = _each(segments[0].row.gross_weight_kg, segments[0].row.count)
        first = segments[0].first
        numbers = [(first, first)]
    else:
        weight_net = _sum(
            [
                None if (e := _each(s.row.net_weight_kg, s.row.count)) is None else e * s.count
                for s in segments
            ]
        )
        weight_gross = _sum(
            [
                None if (e := _each(s.row.gross_weight_kg, s.row.count)) is None else e * s.count
                for s in segments
            ]
        )
        first = None
        numbers = sorted((s.first, s.last) for s in segments)
    return LabelSnap(
        package_no=first if pallet_no is None else None,
        package_total=total,
        pallet_no=pallet_no,
        packages_text=format_numbers(numbers),
        package_count=count,
        marks=_distinct(
            [_marks(s.row, ln, packing_marks) for s, ln in zip(segments, by_line, strict=True)]
        ),
        description=_distinct([s.row.description for s in segments]),
        batch=_distinct([s.row.batch for s in segments]),
        net_weight_kg=weight_net,
        gross_weight_kg=weight_gross,
        dg_lines=list(dict.fromkeys(d for d in dg if d)),
    )


def build_labels(
    packages: Sequence[PackageSnap],
    lines: Sequence[LineSnap],
    *,
    per: str = "package",
    package_range: str | None = None,
    packing_marks: str | None = None,
    limit: int = MAX_LABELS,
) -> list[LabelSnap]:
    """The labels of a packing list, in package order. Raises `LabelsError`:
    `no_packing_list`, `package_range_invalid` or `labels_too_many`."""
    if not packages:
        raise LabelsError("no_packing_list")
    selection = parse_range(package_range) if package_range else None
    segments = _segments(packages, selection)
    if not segments:
        raise LabelsError("package_range_invalid", range=package_range or "")
    total = sum(p.count for p in packages)
    by_no = {line.line_no: line for line in lines}

    # A pallet is one label; a package outside any pallet keeps its own label.
    pallets: dict[str, list[_Segment]] = {}
    singles: list[_Segment] = []
    for segment in segments:
        if per == "pallet" and segment.row.pallet_no:
            pallets.setdefault(segment.row.pallet_no, []).append(segment)
        else:
            singles.append(segment)
    count = len(pallets) + sum(s.count for s in singles)
    if count > limit:
        raise LabelsError("labels_too_many", count=count, limit=limit)

    made: list[tuple[int, LabelSnap]] = []
    for pallet_no, group in pallets.items():
        first = min(s.first for s in group)
        made.append(
            (
                first,
                _label(
                    group,
                    lines=by_no,
                    total=total,
                    packing_marks=packing_marks,
                    pallet_no=pallet_no,
                ),
            )
        )
    for segment in singles:
        for number in range(segment.first, segment.last + 1):
            one = _Segment(segment.row, number, number)
            made.append(
                (
                    number,
                    _label(
                        [one], lines=by_no, total=total, packing_marks=packing_marks, pallet_no=None
                    ),
                )
            )
    return [label for _, label in sorted(made, key=lambda m: m[0])]


def paginate[T](items: Sequence[T], per_page: int) -> list[list[T]]:
    """Sheets of `per_page` items; ceil(N / per_page) of them."""
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    return [list(items[i : i + per_page]) for i in range(0, len(items), per_page)]
