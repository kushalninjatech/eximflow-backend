"""The container load plan (SHP-03e, ADR 0356). Pure, no I/O.

Computed on read from the packing list's package ranges: per container the packages, gross weight
(kg) and volume (m³) summed from the rows, set against the container type's typical payload and
volume, with warnings. No stacking or placement (v1): sums, utilisation and warnings. Unknown
capacity is never guessed: with no figure there is no utilisation.

Weights and volumes come through `packing.row_totals` (Rec 20 unit conversion to KGM and MTQ).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.core import copy
from app.schemas.load_plan import LoadWarningCode
from app.services.shipments import packing

NEAR_PERCENT = Decimal(95)
FULL_PERCENT = Decimal(100)
_WEIGHT_PLACES = Decimal("0.01")
_VOLUME_PLACES = Decimal("0.001")
_PERCENT_PLACES = Decimal("0.1")


@dataclass(frozen=True)
class LineFacts:
    id: uuid.UUID
    line_no: int
    description: str
    imdg_class: str | None = None


@dataclass(frozen=True)
class ContainerFacts:
    id: uuid.UUID
    number: str | None
    size_type: str | None


@dataclass(frozen=True)
class Capacity:
    max_payload_kg: Decimal | None
    internal_volume_cbm: Decimal | None


@dataclass(frozen=True)
class LoadWarningFact:
    code: LoadWarningCode
    container_id: uuid.UUID | None
    detail: str


@dataclass(frozen=True)
class LineLoad:
    line_id: uuid.UUID
    line_no: int
    description: str
    packages: int
    gross_weight_kg: Decimal
    volume_cbm: Decimal | None
    imdg_class: str | None


@dataclass(frozen=True)
class ContainerLoad:
    container_id: uuid.UUID
    container_number: str | None
    size_type: str | None
    capacity_source: str | None
    max_payload_kg: Decimal | None
    internal_volume_cbm: Decimal | None
    packages: int
    gross_weight_kg: Decimal
    volume_cbm: Decimal | None
    payload_utilisation_pct: Decimal | None
    volume_utilisation_pct: Decimal | None
    lines: tuple[LineLoad, ...]
    warnings: tuple[LoadWarningFact, ...]


@dataclass(frozen=True)
class LoadPlan:
    containers: tuple[ContainerLoad, ...]
    unassigned_packages: int
    warnings: tuple[LoadWarningFact, ...] = field(default_factory=tuple)


def _fmt(value: Decimal, places: Decimal) -> str:
    return f"{value.quantize(places, rounding=ROUND_HALF_UP):f}"


def _pct(part: Decimal, whole: Decimal | None) -> Decimal | None:
    if whole is None or whole <= 0:
        return None
    return (part * 100 / whole).quantize(_PERCENT_PLACES, rounding=ROUND_HALF_UP)


@dataclass
class _Tally:
    packages: int = 0
    gross: Decimal = Decimal(0)
    volume: Decimal = Decimal(0)
    missing_volume: int = 0
    missing_weight: int = 0


def _tally(rows: Iterable[tuple[packing.RowFacts, packing.RowTotals]]) -> _Tally:
    tally = _Tally()
    for _, t in rows:
        tally.packages += t.count
        if t.gross_kg is None:
            tally.missing_weight += t.count
        else:
            tally.gross += t.gross_kg
        if t.volume_m3 is None:
            tally.missing_volume += t.count
        else:
            tally.volume += t.volume_m3
    return tally


def _volume(tally: _Tally) -> Decimal | None:
    if tally.packages == 0:
        return Decimal(0).quantize(_VOLUME_PLACES)
    if tally.missing_volume:
        return None
    return tally.volume.quantize(_VOLUME_PLACES, rounding=ROUND_HALF_UP)


def compute(
    rows: Sequence[packing.RowFacts],
    lines: Mapping[uuid.UUID, LineFacts],
    containers: Sequence[ContainerFacts],
    capacities: Mapping[str, Capacity],
) -> LoadPlan:
    """The load plan of a packing list's package rows. `capacities` is keyed by size-type code;
    a container whose type is unknown or has no figures gets no utilisation."""
    paired = [(r, packing.row_totals(r)) for r in rows]
    by_container: dict[uuid.UUID | None, list[tuple[packing.RowFacts, packing.RowTotals]]] = (
        defaultdict(list)
    )
    for pair in paired:
        by_container[pair[0].container_id].append(pair)

    loads: list[ContainerLoad] = []
    for container in containers:
        loads.append(
            _container_load(
                container,
                by_container.get(container.id, []),
                lines,
                capacities.get(container.size_type or ""),
            )
        )
    known = {c.id for c in containers}
    # Rows pointing at a container that is not listed (archived) count as unassigned too.
    unassigned = sum(
        t.count
        for key, items in by_container.items()
        if key is None or key not in known
        for _, t in items
    )
    warnings: list[LoadWarningFact] = []
    if unassigned:
        key = "unassigned_one" if unassigned == 1 else "unassigned_many"
        warnings.append(
            LoadWarningFact(
                LoadWarningCode.UNASSIGNED_PACKAGES,
                None,
                copy.LOAD_PLAN[key].format(count=unassigned),
            )
        )
    return LoadPlan(tuple(loads), unassigned, tuple(warnings))


def _container_load(
    container: ContainerFacts,
    items: list[tuple[packing.RowFacts, packing.RowTotals]],
    lines: Mapping[uuid.UUID, LineFacts],
    capacity: Capacity | None,
) -> ContainerLoad:
    total = _tally(items)
    gross = total.gross.quantize(_WEIGHT_PLACES, rounding=ROUND_HALF_UP)
    volume = _volume(total)
    max_payload = capacity.max_payload_kg if capacity else None
    max_volume = capacity.internal_volume_cbm if capacity else None
    has_capacity = max_payload is not None or max_volume is not None
    payload_pct = _pct(total.gross, max_payload)
    volume_pct = _pct(volume, max_volume) if volume is not None else None

    per_line: dict[uuid.UUID, list[tuple[packing.RowFacts, packing.RowTotals]]] = defaultdict(list)
    for pair in items:
        per_line[pair[0].shipment_line_id].append(pair)
    line_loads: list[LineLoad] = []
    for line_id, line_items in per_line.items():
        facts = lines.get(line_id)
        t = _tally(line_items)
        line_loads.append(
            LineLoad(
                line_id=line_id,
                line_no=facts.line_no if facts else 0,
                description=facts.description if facts else "",
                packages=t.packages,
                gross_weight_kg=t.gross.quantize(_WEIGHT_PLACES, rounding=ROUND_HALF_UP),
                volume_cbm=_volume(t),
                imdg_class=facts.imdg_class if facts else None,
            )
        )
    line_loads.sort(key=lambda x: (x.line_no, str(x.line_id)))

    warnings: list[LoadWarningFact] = []

    def warn(code: LoadWarningCode, key: str, **values: object) -> None:
        warnings.append(LoadWarningFact(code, container.id, copy.LOAD_PLAN[key].format(**values)))

    if max_payload is not None:
        exact = total.gross * 100 / max_payload if max_payload > 0 else Decimal(0)
        if exact > FULL_PERCENT:
            warn(
                LoadWarningCode.OVER_PAYLOAD,
                "over_payload",
                gross=_fmt(total.gross, _WEIGHT_PLACES),
                limit=_fmt(max_payload, _WEIGHT_PLACES),
            )
        elif exact > NEAR_PERCENT:
            warn(
                LoadWarningCode.NEAR_PAYLOAD,
                "near_payload",
                gross=_fmt(total.gross, _WEIGHT_PLACES),
                limit=_fmt(max_payload, _WEIGHT_PLACES),
            )
    if max_volume is not None and volume is not None and volume > max_volume:
        warn(
            LoadWarningCode.OVER_VOLUME,
            "over_volume",
            volume=_fmt(volume, _VOLUME_PLACES),
            limit=_fmt(max_volume, _VOLUME_PLACES),
        )
    if total.missing_volume:
        warn(LoadWarningCode.MISSING_DIMENSIONS, "missing_dimensions", count=total.missing_volume)
    if total.missing_weight:
        warn(LoadWarningCode.MISSING_WEIGHT, "missing_weight", count=total.missing_weight)
    classes = sorted({line.imdg_class for line in line_loads if line.imdg_class})
    if len(classes) > 1:
        warn(LoadWarningCode.DG_MIXED_CLASSES, "dg_mixed_classes", classes=", ".join(classes))

    return ContainerLoad(
        container_id=container.id,
        container_number=container.number,
        size_type=container.size_type,
        capacity_source="typical" if has_capacity else None,
        max_payload_kg=max_payload,
        internal_volume_cbm=max_volume,
        packages=total.packages,
        gross_weight_kg=gross,
        volume_cbm=volume,
        payload_utilisation_pct=payload_pct,
        volume_utilisation_pct=volume_pct,
        lines=tuple(line_loads),
        warnings=tuple(warnings),
    )
