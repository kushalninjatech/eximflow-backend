"""Units of measure: UN/ECE Recommendation 20 codes, aliases seen on trade documents, and exact
Decimal conversions.

Factors are exact by definition (1 lb = 0.45359237 kg, 1 in = 0.0254 m, 1 US gal = 231 in³), so
conversions never go through floats. "ton"/"tons" are refused as ambiguous (metric, short or long);
"MT" on trade documents means metric tonne.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed


class Dimension(StrEnum):
    MASS = "mass"
    VOLUME = "volume"
    LENGTH = "length"
    COUNT = "count"


@dataclass(frozen=True, slots=True)
class Unit:
    code: str  # UN/ECE Rec 20 common code
    name: str
    symbol: str
    dimension: Dimension
    factor: Decimal  # to the dimension's base unit (kg, m³, m, piece)


_FT = Decimal("0.3048")
_IN = Decimal("0.0254")

UNITS: Final[dict[str, Unit]] = {
    u.code: u
    for u in (
        Unit("KGM", "kilogram", "kg", Dimension.MASS, Decimal(1)),
        Unit("GRM", "gram", "g", Dimension.MASS, Decimal("0.001")),
        Unit("TNE", "tonne (metric ton)", "t", Dimension.MASS, Decimal(1000)),
        Unit("LBR", "pound", "lb", Dimension.MASS, Decimal("0.45359237")),
        Unit("ONZ", "ounce", "oz", Dimension.MASS, Decimal("0.45359237") / 16),
        Unit("STN", "ton (US) or short ton", "ton (US)", Dimension.MASS, Decimal("907.18474")),
        Unit("LTN", "ton (UK) or long ton", "ton (UK)", Dimension.MASS, Decimal("1016.0469088")),
        Unit("MTQ", "cubic metre", "m³", Dimension.VOLUME, Decimal(1)),
        Unit("LTR", "litre", "l", Dimension.VOLUME, Decimal("0.001")),
        Unit("MLT", "millilitre", "ml", Dimension.VOLUME, Decimal("0.000001")),
        Unit("FTQ", "cubic foot", "ft³", Dimension.VOLUME, _FT**3),
        Unit("GLL", "US gallon", "gal (US)", Dimension.VOLUME, 231 * _IN**3),
        Unit("MTR", "metre", "m", Dimension.LENGTH, Decimal(1)),
        Unit("CMT", "centimetre", "cm", Dimension.LENGTH, Decimal("0.01")),
        Unit("MMT", "millimetre", "mm", Dimension.LENGTH, Decimal("0.001")),
        Unit("KMT", "kilometre", "km", Dimension.LENGTH, Decimal(1000)),
        Unit("FOT", "foot", "ft", Dimension.LENGTH, _FT),
        Unit("INH", "inch", "in", Dimension.LENGTH, _IN),
        Unit("YRD", "yard", "yd", Dimension.LENGTH, Decimal("0.9144")),
        Unit("H87", "piece", "pc", Dimension.COUNT, Decimal(1)),
        Unit("C62", "one (unit)", "unit", Dimension.COUNT, Decimal(1)),
        Unit("PR", "pair", "pr", Dimension.COUNT, Decimal(2)),
        Unit("DZN", "dozen", "doz", Dimension.COUNT, Decimal(12)),
        Unit("GRO", "gross", "gr", Dimension.COUNT, Decimal(144)),
    )
}

ALIASES: Final[dict[str, str]] = {
    # mass
    "KG": "KGM", "KGS": "KGM", "KILO": "KGM", "KILOS": "KGM", "KILOGRAM": "KGM",
    "KILOGRAMS": "KGM", "KILOGRAMME": "KGM", "KILOGRAMMES": "KGM",
    "G": "GRM", "GM": "GRM", "GMS": "GRM", "GRAM": "GRM", "GRAMS": "GRM",
    "MT": "TNE", "T": "TNE", "TONNE": "TNE", "TONNES": "TNE", "METRIC TON": "TNE",
    "METRIC TONS": "TNE", "MTS": "TNE",
    "LB": "LBR", "LBS": "LBR", "POUND": "LBR", "POUNDS": "LBR",
    "OZ": "ONZ", "OUNCE": "ONZ", "OUNCES": "ONZ",
    "SHORT TON": "STN", "LONG TON": "LTN",
    # volume
    "M3": "MTQ", "M³": "MTQ", "CBM": "MTQ", "CU M": "MTQ", "CUBIC METRE": "MTQ",
    "CUBIC METER": "MTQ", "CUBIC METRES": "MTQ", "CUBIC METERS": "MTQ",
    "L": "LTR", "LT": "LTR", "LTR": "LTR", "LTRS": "LTR", "LITRE": "LTR", "LITRES": "LTR",
    "LITER": "LTR", "LITERS": "LTR",
    "ML": "MLT", "MILLILITRE": "MLT", "MILLILITER": "MLT",
    "FT3": "FTQ", "FT³": "FTQ", "CFT": "FTQ", "CU FT": "FTQ", "CUBIC FEET": "FTQ",
    "US GAL": "GLL", "USG": "GLL", "US GALLON": "GLL", "US GALLONS": "GLL",
    # length
    "M": "MTR", "MTR": "MTR", "MTRS": "MTR", "METRE": "MTR", "METRES": "MTR", "METER": "MTR",
    "METERS": "MTR",
    "CM": "CMT", "CMS": "CMT", "CENTIMETRE": "CMT", "CENTIMETER": "CMT",
    "MM": "MMT", "MILLIMETRE": "MMT", "MILLIMETER": "MMT",
    "KM": "KMT", "KILOMETRE": "KMT", "KILOMETER": "KMT",
    "FT": "FOT", "FEET": "FOT", "FOOT": "FOT",
    "IN": "INH", "INCH": "INH", "INCHES": "INH", '"': "INH",
    "YD": "YRD", "YARD": "YRD", "YARDS": "YRD",
    # count
    "PC": "H87", "PCS": "H87", "PIECE": "H87", "PIECES": "H87", "NOS": "H87", "NO": "H87",
    "EA": "H87", "EACH": "H87", "UNIT": "C62", "UNITS": "C62",
    "PAIR": "PR", "PAIRS": "PR", "PRS": "PR",
    "DOZ": "DZN", "DOZEN": "DZN", "DOZENS": "DZN",
    "GROSS": "GRO",
}  # fmt: skip

AMBIGUOUS: Final[dict[str, tuple[str, ...]]] = {
    "TON": ("MT (metric tonne)", "short ton", "long ton"),
    "TONS": ("MT (metric tonne)", "short ton", "long ton"),
    "GAL": ("US gallon", "litres"),
    "GALLON": ("US gallon", "litres"),
    "GALLONS": ("US gallon", "litres"),
}


class IncompatibleUnitsError(ValueError):
    pass


def normalize_unit(raw: str) -> Result[str]:
    """Map a code, symbol or common alias to a Rec 20 code. Case- and punctuation-tolerant."""
    key = re.sub(r"\s+", " ", raw.strip().upper()).rstrip(".")
    if not key:
        return failed(ValidationCode.REQUIRED, field="Unit")
    if key in AMBIGUOUS:
        return failed(
            ValidationCode.UNIT_AMBIGUOUS, unit=raw.strip(), options=", ".join(AMBIGUOUS[key])
        )
    if key in UNITS:
        return passed(key)
    if key in ALIASES:
        return passed(ALIASES[key])
    return failed(ValidationCode.UNIT_UNKNOWN, unit=raw.strip())


def unit(code: str) -> Unit:
    """The unit for a code or alias; raises ValueError if unknown or ambiguous."""
    r = normalize_unit(code)
    if not r.ok or r.value is None:
        raise ValueError(r.message)
    return UNITS[r.value]


def convert(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    """Exact conversion between units of the same dimension."""
    if not isinstance(value, Decimal):
        raise TypeError("convert() needs a Decimal, never a float")
    src, dst = unit(from_unit), unit(to_unit)
    if src.dimension is not dst.dimension:
        raise IncompatibleUnitsError(f"{src.code} -> {dst.code}")
    if src.code == dst.code:
        return value
    return value * src.factor / dst.factor


def check_convertible(from_unit: str, to_unit: str) -> Result[tuple[str, str]]:
    a, b = normalize_unit(from_unit), normalize_unit(to_unit)
    if not a.ok or not b.ok or a.value is None or b.value is None:
        return Result(value=None, issues=(*a.issues, *b.issues))
    if UNITS[a.value].dimension is not UNITS[b.value].dimension:
        return failed(ValidationCode.UNIT_INCOMPATIBLE, from_unit=a.value, to_unit=b.value)
    return passed((a.value, b.value))


@dataclass(frozen=True, slots=True)
class Quantity:
    """A Decimal value with its Rec 20 unit code."""

    value: Decimal
    unit: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, Decimal):
            raise TypeError("Quantity.value must be a Decimal, never a float")
        object.__setattr__(self, "unit", unit(self.unit).code)

    @property
    def dimension(self) -> Dimension:
        return UNITS[self.unit].dimension

    def to(self, target: str) -> Quantity:
        code = unit(target).code
        return Quantity(convert(self.value, self.unit, code), code)
