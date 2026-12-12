"""Package labels from a packing list (ADR 0360). Pure: no database, no rendering.

`build_labels` expands the packing list's package ranges (1-20 of line 1, 21-30 of line 2 ...)
into one label per package, or one per pallet, honouring an optional package range, and refuses
more than `MAX_LABELS` labels before it expands anything. `paginate` lays labels on sheets, and
`fit_per_page` picks the sheet layout the labels' longest text fits in.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from app.services.compose.context import LabelSnap, LineSnap, PackageSnap

MAX_LABELS: Final = 2_000
MAX_RANGE_TEXT: Final = 200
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
    zero, a descending range, letters, more than `MAX_RANGE_TEXT` characters) is
    `package_range_invalid`."""
    if len(text) > MAX_RANGE_TEXT:
        raise LabelsError("package_range_invalid", range=text[:MAX_RANGE_TEXT] + "...")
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


def _description(row: PackageSnap, line: LineSnap | None) -> str | None:
    """The product's customs description when it has one, else the packing list's description."""
    customs = line.customs_description.strip() if line and line.customs_description else ""
    return customs or row.description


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
        description=_distinct(
            [_description(s.row, ln) for s, ln in zip(segments, by_line, strict=True)]
        ),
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
    if selection is not None and sum(b - a + 1 for a, b in selection) != sum(
        s.count for s in segments
    ):  # part of the range names packages the packing list doesn't have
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


# ------------------------------------------------------------------ sheet layouts

# labels per A4 sheet -> (columns, rows, label width mm, label height mm) inside 8 mm margins
SHEET_GRIDS: Final[dict[int, tuple[int, int, int, int]]] = {
    1: (1, 1, 194, 277),
    2: (1, 2, 194, 138),
    4: (2, 2, 96, 138),
    6: (2, 3, 96, 91),
    8: (2, 4, 96, 68),
}
THERMAL_GRID: Final = (1, 1, 92, 138)  # one 100 x 150 mm page per label, 4 mm margins

_PT = 25.4 / 72  # one point in millimetres
_PADDING_MM = 7.0  # the label's padding and border


def _lines(text: str, font_pt: float, inner_mm: float) -> int:
    """Lines `text` takes at `font_pt` in `inner_mm`: a generous average glyph width (0.65 em, bold
    included) so the estimate errs towards "too long"."""
    per_line = max(1, int(inner_mm / (font_pt * _PT * 0.65)))
    return sum(max(1, math.ceil(len(part) / per_line)) for part in text.split("\n"))


def label_height_mm(
    label: LabelSnap,
    *,
    width_mm: float,
    consignee: str,
    destination: str,
    buyer_labelling: str | None,
) -> float:
    """About how tall `label`'s text is when printed `width_mm` wide (the template's font sizes)."""
    inner = width_mm - _PADDING_MM

    def block(text: str, pt: float, extra: float = 0.0) -> float:
        return _lines(text, pt, inner) * pt * _PT * 1.25 + extra

    head = (
        f"Pallet {label.pallet_no} Packages {label.packages_text}"
        if (label.package_no is None)
        else f"{label.package_no} / {label.package_total}"
    )
    total = block(head, 20)
    if label.marks:
        total += 7 * _PT * 1.25 + block(label.marks, 9)
    total += block(f"{consignee} / {destination}", 11, 2)
    total += block(f"{label.description or ''} Batch {label.batch or ''}", 10, 2)
    if label.net_weight_kg is not None or label.gross_weight_kg is not None:
        total += block("N 0000000.000 KG / G 0000000.000 KG", 9, 2)
    total += sum(block(d, 9, 3) for d in label.dg_lines)
    if buyer_labelling:
        total += block(buyer_labelling, 8, 3)
    return total + _PADDING_MM


def fit_per_page(
    labels: Sequence[LabelSnap],
    *,
    requested: int,
    consignee: str,
    destination: str,
    buyer_labelling: str | None,
) -> int:
    """The requested labels per A4 sheet, or the next larger label size (fewer per sheet) when the
    longest label's text would not fit the requested one: a label never loses text to its box.
    One label per sheet is the last resort; there the label may run on to the next page."""
    for per_page in sorted((k for k in SHEET_GRIDS if k <= requested), reverse=True):
        _, _, width, height = SHEET_GRIDS[per_page]
        if per_page == 1 or all(
            label_height_mm(
                label,
                width_mm=width,
                consignee=consignee,
                destination=destination,
                buyer_labelling=buyer_labelling,
            )
            <= height
            for label in labels
        ):
            return per_page
    return 1
