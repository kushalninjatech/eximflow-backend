"""Verified gross mass (SOLAS VI/2; IMO MSC.1/Circ.1475, checked 2026-12-01). Pure, no I/O.

- Method 1 (§5.1.1): the packed and sealed container is weighed; the weighed figure is the VGM.
- Method 2 (§5.1.2): all packages and cargo items, including pallets, dunnage and other packing
  and securing material, are weighed and the container's tare mass is added. The method must be
  certified by the competent authority of the State where packing was completed (§5.1.2.3);
  bulk cargo that can't be weighed item by item needs method 1 (§5.1.2.2).
- The container must not be packed beyond the maximum gross mass on its CSC safety approval
  plate (§10.1, SOLAS VI/5); the tare is the one marked on the container (§12.1, ISO 6346).
- Accuracy standards are the State's (§7.1): no tolerance is applied here. A method 1 figure that
  differs from tare + contents is reported (`difference`), never corrected or refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.shipment_constants import VgmMethod
from app.validators.units import convert


class VgmError(ValueError):
    """The declaration can't be accepted; `code` is a stable reason for the client."""

    def __init__(self, code: str, message: str, **data: object) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


@dataclass(frozen=True)
class VgmInput:
    method: VgmMethod
    unit: str
    verified_gross_mass: Decimal | None
    tare_mass: Decimal | None
    cargo_mass: Decimal | None
    packing_mass: Decimal | None
    max_gross_mass: Decimal | None
    # From master data when the person didn't give them (in `unit`): the container's marked tare
    # and the gross weights of what was packed into it.
    container_tare: Decimal | None = None
    contents_gross: Decimal | None = None


@dataclass(frozen=True)
class VgmResult:
    verified_gross_mass: Decimal
    tare_mass: Decimal | None
    cargo_mass: Decimal | None
    packing_mass: Decimal | None
    # Method 1: what tare + contents (+ packing) add up to, and the weighed figure minus that.
    expected_gross_mass: Decimal | None
    difference: Decimal | None


def in_unit(value: Decimal | None, from_unit: str | None, to_unit: str) -> Decimal | None:
    """`value` (in `from_unit`) expressed in `to_unit`, rounded to 4 places; None stays None."""
    if value is None or from_unit is None:
        return None
    return convert(value, from_unit, to_unit).quantize(Decimal("0.0001"))


def compute(data: VgmInput) -> VgmResult:
    tare = data.tare_mass if data.tare_mass is not None else data.container_tare
    packing = data.packing_mass
    if data.method is VgmMethod.METHOD_2:
        cargo = data.cargo_mass if data.cargo_mass is not None else data.contents_gross
        if tare is None:
            raise VgmError(
                "vgm_tare_required",
                "Method 2 adds the container's tare: give it (it is marked on the container).",
            )
        if cargo is None:
            raise VgmError(
                "vgm_cargo_required",
                "Method 2 adds the weighed packages and cargo items: give their mass, or record"
                " the gross weights of what was packed into the container.",
            )
        total = cargo + (packing or Decimal(0)) + tare
        if data.verified_gross_mass is not None and data.verified_gross_mass != total:
            raise VgmError(
                "vgm_sum_mismatch",
                f"Method 2: the parts add up to {_fmt(total)} {data.unit}, not"
                f" {_fmt(data.verified_gross_mass)}.",
                computed=str(total),
            )
        vgm, expected, difference = total, None, None
    else:
        assert data.verified_gross_mass is not None  # the schema requires it for method 1
        vgm = data.verified_gross_mass
        cargo = data.cargo_mass
        known = data.cargo_mass if data.cargo_mass is not None else data.contents_gross
        expected = (
            tare + known + (packing or Decimal(0))
            if tare is not None and known is not None
            else None
        )
        difference = vgm - expected if expected is not None else None
    if tare is not None and vgm <= tare:
        raise VgmError(
            "vgm_not_above_tare",
            f"A packed container weighs more than its tare ({_fmt(tare)} {data.unit}).",
        )
    if data.max_gross_mass is not None and vgm > data.max_gross_mass:
        raise VgmError(
            "vgm_exceeds_max_gross",
            f"{_fmt(vgm)} {data.unit} is above the container's maximum gross mass"
            f" ({_fmt(data.max_gross_mass)} {data.unit}, CSC plate). It can't be loaded.",
        )
    return VgmResult(
        verified_gross_mass=vgm,
        tare_mass=tare,
        cargo_mass=cargo,
        packing_mass=packing,
        expected_gross_mass=expected,
        difference=difference,
    )


def _fmt(value: Decimal) -> str:
    return format(value.normalize(), "f")
