"""Analytical units on specifications and certificates of analysis (ADR 0133 §4). Pure.

Results are reported in many spellings of a few units (`%`, `% w/w`, `wt%`; `ppm`, `mg/kg`). A
unit is canonicalised (case, spacing, `µ`/`u`, degree signs, UN/ECE Rec 20 codes where one exists)
and converted only inside its family, with exact Decimal factors:

- mass fraction (base 1): %, g/100 g, g/kg, ppm = mg/kg, mg/100 g, ppb = µg/kg;
- concentration in a liquid (base g/L): g/L, g/100 mL, mg/L, µg/L;
- temperature (base kelvin, affine): °C, °F, K.

A mass fraction never converts to a concentration (that needs a density), `% v/v` and `% w/v` are
not mass fractions, and any other unit (Hazen, CFU/g, pH) is equal only to its own spelling.
Unknown means "can't judge", never a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import Final


class Family(StrEnum):
    MASS_FRACTION = "mass_fraction"
    CONCENTRATION = "concentration"
    TEMPERATURE = "temperature"


@dataclass(frozen=True, slots=True)
class _Unit:
    code: str
    family: Family
    # Linear factor to the family's base (temperature: unused, see `_to_kelvin`).
    factor: Decimal


_UNITS: Final[dict[str, _Unit]] = {
    u.code: u
    for u in (
        _Unit("%", Family.MASS_FRACTION, Decimal("0.01")),
        _Unit("g/100 g", Family.MASS_FRACTION, Decimal("0.01")),
        _Unit("g/kg", Family.MASS_FRACTION, Decimal("0.001")),
        _Unit("mg/100 g", Family.MASS_FRACTION, Decimal("0.00001")),
        _Unit("ppm", Family.MASS_FRACTION, Decimal("0.000001")),
        _Unit("ppb", Family.MASS_FRACTION, Decimal("0.000000001")),
        _Unit("g/L", Family.CONCENTRATION, Decimal(1)),
        _Unit("g/100 mL", Family.CONCENTRATION, Decimal(10)),
        _Unit("mg/L", Family.CONCENTRATION, Decimal("0.001")),
        _Unit("µg/L", Family.CONCENTRATION, Decimal("0.000001")),
        _Unit("°C", Family.TEMPERATURE, Decimal(1)),
        _Unit("°F", Family.TEMPERATURE, Decimal(1)),
        _Unit("K", Family.TEMPERATURE, Decimal(1)),
    )
}

# Normalised spelling (see `_key`) -> canonical code.
# TODO(verify): the UN/ECE Rec 20 common codes used as aliases (P1 percent, 59 ppm, 61 ppb, J33
# µg/kg, GK g/kg, M1 mg/L, H29 µg/L, CEL, FAH, KEL) against the current Rec 20 code list.
_ALIASES: Final[dict[str, str]] = {
    # mass fraction
    "%": "%",
    "percent": "%",
    "pct": "%",
    "%w/w": "%",
    "%m/m": "%",
    "wt%": "%",
    "%wt": "%",
    "p1": "%",
    "g/100g": "g/100 g",
    "g/kg": "g/kg",
    "gk": "g/kg",
    "mg/100g": "mg/100 g",
    "ppm": "ppm",
    "mg/kg": "ppm",
    "59": "ppm",
    "ppb": "ppb",
    "ug/kg": "ppb",
    "61": "ppb",
    "j33": "ppb",
    # concentration in a liquid
    "g/l": "g/L",
    "g/100ml": "g/100 mL",
    "mg/l": "mg/L",
    "m1": "mg/L",
    "ug/l": "µg/L",
    "h29": "µg/L",
    # temperature
    "°c": "°C",
    "c": "°C",
    "degc": "°C",
    "cel": "°C",
    "°f": "°F",
    "f": "°F",
    "degf": "°F",
    "fah": "°F",
    "k": "K",
    "kel": "K",
}

_KELVIN_OFFSET = Decimal("273.15")


def _key(raw: str) -> str:
    """Spelling-insensitive key: case-folded, no spaces, `µ`/`μ` as `u`, `º` as `°`."""
    text = raw.strip().casefold().replace("µ", "u").replace("μ", "u").replace("º", "°")
    text = text.replace("deg ", "deg").replace("degree ", "deg").replace("degrees ", "deg")
    return re.sub(r"\s+", "", text)


def canonical_unit(raw: str | None) -> str | None:
    """The canonical spelling of a known unit, else the trimmed lower-case spelling with single
    spaces (so `CFU / g` and `cfu / g` compare equal). None for no unit."""
    if raw is None or not raw.strip():
        return None
    known = _ALIASES.get(_key(raw))
    if known is not None:
        return known
    return re.sub(r"\s+", " ", raw.strip().casefold())


def same_unit(a: str | None, b: str | None) -> bool:
    return canonical_unit(a) == canonical_unit(b)


def _to_kelvin(value: Decimal, code: str) -> Decimal:
    if code == "°C":
        return value + _KELVIN_OFFSET
    if code == "°F":
        return (value - 32) * 5 / 9 + _KELVIN_OFFSET
    return value


def _from_kelvin(value: Decimal, code: str) -> Decimal:
    if code == "°C":
        return value - _KELVIN_OFFSET
    if code == "°F":
        return (value - _KELVIN_OFFSET) * 9 / 5 + 32
    return value


def convert(value: Decimal, from_unit: str | None, to_unit: str | None) -> Decimal | None:
    """`value` in `from_unit` expressed in `to_unit`, or None when they don't convert."""
    src, dst = canonical_unit(from_unit), canonical_unit(to_unit)
    if src == dst:
        return value
    a, b = _UNITS.get(src or ""), _UNITS.get(dst or "")
    if a is None or b is None or a.family is not b.family:
        return None
    with localcontext() as ctx:
        ctx.prec = 40
        if a.family is Family.TEMPERATURE:
            out = _from_kelvin(_to_kelvin(value, a.code), b.code)
        else:
            out = value * a.factor / b.factor
        return plain(out)


def plain(value: Decimal) -> Decimal:
    """Without trailing zeros and never in exponent form (5000, not 5E+3)."""
    if value == value.to_integral_value():
        return value.quantize(Decimal(1))
    return value.normalize()
