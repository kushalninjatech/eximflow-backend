"""Split and merge rules, pure (ADR 0351): the quantity maths of a part line and the guards.

No I/O: the coordinator gathers the facts under its row locks, asks these functions, and turns
their typed answers into problem+json errors.

Rounding of a part (`proportional_split`):

- the quantity moved is what the person asked for; it may not carry more decimals than the unit
  allows (whole numbers for counted and packaging units, 4 decimals otherwise);
- packages, weights, volume and value move in proportion to the quantity, rounded half-up on the
  moved part (packages to whole packages, weights and volume to 4 decimals, value to the
  currency's minor units); the remainder stays on the source, so the two parts always add up to
  the line exactly and neither is ever negative;
- a figure the line doesn't have (no weights, no volume, no value) stays absent on both parts.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.core.reference_constants import UnitKind
from app.core.shipment_constants import TERMINAL_STATUSES, OpsState, ShipmentStatus

# NUMERIC(18,4): the scale of every stored quantity, weight and volume.
MEASURE_PLACES = 4
# Units that only come whole (pieces, pairs, cartons, drums ...).
WHOLE_UNIT_KINDS = frozenset({UnitKind.COUNT.value, UnitKind.PACKAGING.value})
# Ops states in which cargo can still be re-planned: before the cargo is gated in or sailed.
SPLITTABLE_OPS = frozenset({OpsState.PLANNING, OpsState.BOOKED, OpsState.CARGO_READY})
MERGE_TARGET_OPS = SPLITTABLE_OPS
MERGE_SOURCE_OPS = frozenset({OpsState.PLANNING})
# What a merge source may not have: it would stay behind on the cancelled source.
CHILD_KINDS = ("booking", "container", "document", "task", "licence_drawdown")
# What a line to move may not hold: it points at the line and its shipment, and a part line
# would be over-reserved (a lot allocation) or a drawdown left on the wrong shipment.
RESERVATION_KINDS = ("lot_allocation", "licence_drawdown")
# Fields that must agree for shipments to be merged, in the order they are reported.
MERGE_FIELDS = ("customer", "consignee", "trade_direction", "currency", "incoterm", "entity")


def quantity_places(unit_kind: str | None) -> int:
    """Decimals a quantity in a unit of this kind may carry (unknown units: the column's)."""
    return 0 if unit_kind in WHOLE_UNIT_KINDS else MEASURE_PLACES


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LineFigures:
    """The figures of a cargo line that are shared out when it is split."""

    quantity: Decimal
    packages_count: int | None = None
    net_weight: Decimal | None = None
    gross_weight: Decimal | None = None
    volume: Decimal | None = None
    value_amount: Decimal | None = None


@dataclass(frozen=True)
class SplitParts:
    """What moves to the new shipment and what stays (`kept` is None when the line moves whole)."""

    moved: LineFigures
    kept: LineFigures | None

    @property
    def whole(self) -> bool:
        return self.kept is None


class SplitQuantityProblem(StrEnum):
    NOT_POSITIVE = "not_positive"
    ABOVE_LINE = "above_line"
    PRECISION = "precision"
    PACKAGES = "packages"
    UNKNOWN_LINE = "unknown_line"
    DUPLICATE_LINE = "duplicate_line"


class SplitQuantityError(ValueError):
    def __init__(self, problem: SplitQuantityProblem) -> None:
        super().__init__(problem.value)
        self.problem = problem


def proportional_split(
    line: LineFigures,
    quantity: Decimal,
    *,
    quantity_places: int = MEASURE_PLACES,
    money_places: int = 2,
    packages_count: int | None = None,
) -> SplitParts:
    """Share a line out: `quantity` (and `packages_count`, when given) moves, the rest stays.
    Raises `SplitQuantityError` for a quantity that is not above zero, above the line's, finer
    than the unit allows, or a package count that doesn't fit."""
    if not quantity.is_finite() or quantity <= 0:
        raise SplitQuantityError(SplitQuantityProblem.NOT_POSITIVE)
    if quantity > line.quantity:
        raise SplitQuantityError(SplitQuantityProblem.ABOVE_LINE)
    if _round(quantity, quantity_places) != quantity:
        raise SplitQuantityError(SplitQuantityProblem.PRECISION)
    if packages_count is not None and (
        packages_count < 0 or line.packages_count is None or packages_count > line.packages_count
    ):
        raise SplitQuantityError(SplitQuantityProblem.PACKAGES)
    if quantity == line.quantity:
        if packages_count is not None and packages_count != line.packages_count:
            raise SplitQuantityError(SplitQuantityProblem.PACKAGES)
        return SplitParts(moved=line, kept=None)

    ratio = quantity / line.quantity

    def part(total: Decimal | None, places: int) -> tuple[Decimal | None, Decimal | None]:
        if total is None:
            return None, None
        moved = min(max(_round(total * ratio, places), Decimal(0)), total)
        return moved, total - moved

    packages_moved: int | None = packages_count
    if packages_moved is None and line.packages_count is not None:
        share = _round(Decimal(line.packages_count) * ratio, 0)
        packages_moved = min(max(int(share), 0), line.packages_count)
    packages_kept = (
        None if line.packages_count is None else line.packages_count - (packages_moved or 0)
    )
    net = part(line.net_weight, MEASURE_PLACES)
    gross = part(line.gross_weight, MEASURE_PLACES)
    volume = part(line.volume, MEASURE_PLACES)
    value = part(line.value_amount, money_places)
    moved = LineFigures(quantity, packages_moved, net[0], gross[0], volume[0], value[0])
    kept = LineFigures(
        line.quantity - quantity, packages_kept, net[1], gross[1], volume[1], value[1]
    )
    return SplitParts(moved=moved, kept=kept)


def check_requested_lines(requested: Sequence[uuid.UUID], known: Iterable[uuid.UUID]) -> None:
    """Every requested line id is a line of the source, once."""
    known_ids = set(known)
    seen: set[uuid.UUID] = set()
    for line_id in requested:
        if line_id not in known_ids:
            raise SplitQuantityError(SplitQuantityProblem.UNKNOWN_LINE)
        if line_id in seen:
            raise SplitQuantityError(SplitQuantityProblem.DUPLICATE_LINE)
        seen.add(line_id)


def takes_everything(parts: Iterable[SplitParts], *, source_line_count: int) -> bool:
    """The split would move every line of the source whole, leaving it empty."""
    parts = list(parts)
    return len(parts) == source_line_count and all(p.whole for p in parts)


# ---------------------------------------------------------------- guards


class NotSplittable(StrEnum):
    """Why a shipment can't be split (or be the target of a merge) any more."""

    CLOSED = "closed"
    SAILED = "sailed"
    FINAL_DOCUMENT = "final_document"


def split_refusal(
    status: str, ops: str, *, has_final_document: bool, allowed_ops: frozenset[OpsState]
) -> NotSplittable | None:
    if ShipmentStatus(status) in TERMINAL_STATUSES:
        return NotSplittable.CLOSED
    if OpsState(ops) not in allowed_ops:
        return NotSplittable.SAILED
    if has_final_document:
        return NotSplittable.FINAL_DOCUMENT
    return None


def merge_source_ok(status: str, ops: str) -> bool:
    return ShipmentStatus(status) not in TERMINAL_STATUSES and OpsState(ops) in MERGE_SOURCE_OPS


@dataclass(frozen=True)
class MergeKey:
    """What must agree between the merge target and each source.

    `consignee` is the consignee party's id, or (no party) its normalised free-text block
    (`consignee_label`), so two different typed consignees never merge silently. `currency` is
    the currency of the shipment's valued lines; a shipment with no valued line has none yet."""

    customer: uuid.UUID
    consignee: uuid.UUID | str | None
    trade_direction: str
    currency: str | None
    incoterm: str
    entity: uuid.UUID


def consignee_label(party_id: uuid.UUID | None, text: str | None) -> uuid.UUID | str | None:
    """The consignee to compare: the party, else the free text with case and spacing ignored."""
    if party_id is not None:
        return party_id
    folded = " ".join((text or "").split()).casefold()
    return folded or None


def incompatible_fields(target: MergeKey, sources: Iterable[MergeKey]) -> list[str]:
    """The fields (of `MERGE_FIELDS`) on which the shipments disagree. Each field but currency
    is compared between the target and every source. Currency is compared across all of them
    together: one merged shipment carries one currency, so two sources in different currencies
    are incompatible even when the target has no value yet."""
    keys = list(sources)
    found: set[str] = set()
    for source in keys:
        for name in MERGE_FIELDS:
            if name != "currency" and getattr(target, name) != getattr(source, name):
                found.add(name)
    currencies = {key.currency for key in (target, *keys) if key.currency is not None}
    if len(currencies) > 1:
        found.add("currency")
    return [name for name in MERGE_FIELDS if name in found]


def child_kinds(
    *,
    bookings: int,
    containers: int,
    documents: int,
    open_tasks: int,
    licence_drawdowns: int = 0,
) -> list[str]:
    """The kinds of records a merge source still has (each would stay on the cancelled source)."""
    counts = dict(
        zip(
            CHILD_KINDS,
            (bookings, containers, documents, open_tasks, licence_drawdowns),
            strict=True,
        )
    )
    return [kind for kind in CHILD_KINDS if counts[kind] > 0]


def reservation_kinds(*, lot_allocations: int, licence_drawdowns: int) -> list[str]:
    """What still points at a line to move: active lot allocations, unreversed drawdowns."""
    counts = dict(zip(RESERVATION_KINDS, (lot_allocations, licence_drawdowns), strict=True))
    return [kind for kind in RESERVATION_KINDS if counts[kind] > 0]


def lock_order(ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    """Ascending, without repeats: every writer locks shipments in this order (no deadlocks).
    Python orders UUIDs by their 128-bit value, the same order as PostgreSQL's `uuid`."""
    return sorted(set(ids))
