"""Packing arithmetic (ADR 0082), pure: weights per package, volume, and how a quantity packs.

`plan_packing` is the seam the packing-list builder (C2) calls: given a packing configuration and
a quantity in the packing's own unit, it returns the number of packages (full and the last part),
net and gross weight, volume, pallets and containers. Exact `Decimal`; weights to 4 decimals,
volume to 6 (cubic metres).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

WEIGHT_PLACES = Decimal("0.0001")
CBM_PLACES = Decimal("0.000001")


class PackingError(ValueError):
    """A packing's figures contradict each other. `code` is a key of `copy.PRODUCT_CATALOG`."""

    def __init__(self, code: str, **params: str) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass(frozen=True, slots=True)
class Weights:
    net: Decimal | None
    tare: Decimal | None
    gross: Decimal | None


def resolve_weights(net: Decimal | None, tare: Decimal | None, gross: Decimal | None) -> Weights:
    """Fill the third weight from the other two (gross = net + tare); all three must agree."""
    if net is not None and tare is not None and gross is not None:
        if net + tare != gross:
            raise PackingError("weights_disagree", expected=str(net + tare))
        return Weights(net, tare, gross)
    if net is not None and tare is not None:
        return Weights(net, tare, net + tare)
    if net is not None and gross is not None:
        if gross < net:
            raise PackingError("gross_below_net")
        return Weights(net, gross - net, gross)
    if tare is not None and gross is not None:
        if gross <= tare:
            raise PackingError("gross_below_tare")
        return Weights(gross - tare, tare, gross)
    return Weights(net, tare, gross)


def volume_cbm(
    length: Decimal, width: Decimal, height: Decimal, metres_per_unit: Decimal
) -> Decimal:
    """Cubic metres of a box measured in a length unit (`metres_per_unit`: CMT 0.01, INH 0.0254)."""
    value = (length * metres_per_unit) * (width * metres_per_unit) * (height * metres_per_unit)
    result = value.quantize(CBM_PLACES, rounding=ROUND_HALF_UP)
    if result <= 0:
        raise PackingError("volume_too_small")
    return result


@dataclass(frozen=True, slots=True)
class PackingSpec:
    """One packing, quantities in the packing's own unit."""

    quantity_per_package: Decimal
    net_weight: Decimal | None = None
    tare_weight: Decimal | None = None
    gross_weight: Decimal | None = None
    weight_unit: str | None = None
    volume_cbm: Decimal | None = None
    packages_per_pallet: int | None = None
    # ISO 6346 container type -> packages that fill one container.
    container_fill: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PackingPlan:
    quantity: Decimal
    packages: int
    full_packages: int
    # What the last package holds when it isn't full (None: every package is full).
    last_package_quantity: Decimal | None
    net_weight: Decimal | None
    gross_weight: Decimal | None
    weight_unit: str | None
    volume_cbm: Decimal | None
    pallets: int | None
    # ISO 6346 type -> containers needed for these packages.
    containers: dict[str, int]


def _ceil_div(a: Decimal, b: Decimal) -> int:
    return int((a / b).to_integral_value(rounding=ROUND_CEILING))


def plan_packing(spec: PackingSpec, quantity: Decimal) -> PackingPlan:
    """How `quantity` (in the packing's unit, > 0) packs.

    Net weight follows the quantity (a part-filled package holds part of the net weight); each
    package adds its tare, so the gross weight is known when net and tare are. Volume, pallets and
    containers count whole packages.
    """
    if quantity <= 0:
        raise PackingError("quantity_positive")
    per = spec.quantity_per_package
    full = int((quantity / per).to_integral_value(rounding=ROUND_FLOOR))
    remainder = quantity - per * full
    packages = full + (1 if remainder > 0 else 0)
    weights = resolve_weights(spec.net_weight, spec.tare_weight, spec.gross_weight)
    net = None
    if weights.net is not None:
        net = (weights.net * quantity / per).quantize(WEIGHT_PLACES, rounding=ROUND_HALF_UP)
    gross = None
    if net is not None and weights.tare is not None:
        gross = net + (weights.tare * packages).quantize(WEIGHT_PLACES)
    elif weights.gross is not None and remainder == 0:
        gross = (weights.gross * packages).quantize(WEIGHT_PLACES)
    volume = None
    if spec.volume_cbm is not None:
        volume = (spec.volume_cbm * packages).quantize(CBM_PLACES)
    pallets = None
    if spec.packages_per_pallet:
        pallets = _ceil_div(Decimal(packages), Decimal(spec.packages_per_pallet))
    containers = {
        kind: _ceil_div(Decimal(packages), Decimal(n))
        for kind, n in sorted(spec.container_fill.items())
        if n > 0
    }
    return PackingPlan(
        quantity=quantity,
        packages=packages,
        full_packages=full,
        last_package_quantity=remainder if remainder > 0 else None,
        net_weight=net,
        gross_weight=gross,
        weight_unit=spec.weight_unit if net is not None or gross is not None else None,
        volume_cbm=volume,
        pallets=pallets,
        containers=containers,
    )
