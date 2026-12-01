"""ISO 6346 freight container identification and size/type codes.

Container number: owner code (3 letters) + equipment category (U freight, J detachable
equipment, Z trailer/chassis) + 6-digit serial + check digit. The check digit is
Σ value(c_i)·2^i (i = 0…9) mod 11 mod 10, where letters take the values 10…38 skipping
multiples of 11 (A=10, B=12 … K=21, L=23 … U=32, V=34 … Z=38).

Size/type code (ISO 6346:1995 §4): length code + height code + 2-character type code,
e.g. 22G1 = 20 ft, 8'6" high, general purpose with passive vents.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed, warning

_SEPARATORS = re.compile(r"[\s\-./]+")
_CONTAINER_RE = re.compile(r"^[A-Z]{3}[A-Z]\d{7}$")
CATEGORIES: Final[dict[str, str]] = {
    "U": "freight container",
    "J": "detachable freight container-related equipment",
    "Z": "trailer or chassis",
}


def _letter_values() -> dict[str, int]:
    values: dict[str, int] = {}
    v = 10
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if v % 11 == 0:
            v += 1
        values[c] = v
        v += 1
    return values


_VALUES: Final[dict[str, int]] = {**{str(d): d for d in range(10)}, **_letter_values()}


def normalize_container_number(raw: str) -> str:
    """Strip spaces, dashes, dots and slashes; upper-case. 'abcu 123456-5' -> 'ABCU1234565'."""
    return _SEPARATORS.sub("", raw).upper()


def container_check_digit(first_ten: str) -> int:
    """The ISO 6346 check digit (0-9) for owner code + category + serial."""
    total = sum(_VALUES[c] * (1 << i) for i, c in enumerate(first_ten))
    return total % 11 % 10


def validate_container_number(raw: str) -> Result[str]:
    value = normalize_container_number(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field="Container number")
    if not _CONTAINER_RE.match(value):
        return failed(ValidationCode.CONTAINER_FORMAT)
    if value[3] not in CATEGORIES:
        return failed(ValidationCode.CONTAINER_CATEGORY, value)
    expected = container_check_digit(value[:10])
    actual = int(value[10])
    if expected != actual:
        return failed(ValidationCode.CONTAINER_CHECK_DIGIT, value, expected=expected, actual=actual)
    total = sum(_VALUES[c] * (1 << i) for i, c in enumerate(value[:10]))
    if total % 11 == 10:
        return passed(value, warning(ValidationCode.CONTAINER_CHECK_DIGIT_TEN))
    return passed(value)


def format_container_number(value: str) -> str:
    """'ABCU1234565' -> 'ABCU 123456 5' (the marking layout on the container)."""
    v = normalize_container_number(value)
    return f"{v[:4]} {v[4:10]} {v[10:]}"


# ---------------------------------------------------------------------------------------------
# Size / type codes (ISO 6346:1995)

# First character: length. Value is (feet label, TEU).
LENGTH_CODES: Final[dict[str, tuple[str, Decimal]]] = {
    "1": ("10 ft", Decimal("0.5")),
    "2": ("20 ft", Decimal("1")),
    "3": ("30 ft", Decimal("1.5")),
    "4": ("40 ft", Decimal("2")),
    "L": ("45 ft", Decimal("2.25")),
    "M": ("48 ft", Decimal("2.4")),
}
# Second character: height (width 8 ft).
HEIGHT_CODES: Final[dict[str, str]] = {
    "0": "8 ft",
    "2": "8 ft 6 in",
    "4": "9 ft",
    "5": "9 ft 6 in",
    "6": "over 9 ft 6 in",
    "8": "4 ft 3 in",
    "9": "4 ft or less",
}
# Third + fourth characters: type group and detail.
TYPE_CODES: Final[dict[str, tuple[str, str]]] = {
    "G0": ("GP", "General purpose, openings at one or both ends"),
    "G1": ("GP", "General purpose with passive vents"),
    "G2": ("GP", "General purpose, openings at ends and full side openings"),
    "G3": ("GP", "General purpose, openings at ends and partial side openings"),
    "V0": ("VH", "Ventilated, non-mechanical vents"),
    "V2": ("VH", "Ventilated, mechanical system inside"),
    "V4": ("VH", "Ventilated, mechanical system outside"),
    "B0": ("BU", "Dry bulk, closed"),
    "B1": ("BU", "Dry bulk, airtight"),
    "B3": ("BK", "Dry bulk, horizontal discharge, test pressure 150 kPa"),
    "B4": ("BK", "Dry bulk, horizontal discharge, test pressure 265 kPa"),
    "B5": ("BK", "Dry bulk, tipping discharge, test pressure 150 kPa"),
    "B6": ("BK", "Dry bulk, tipping discharge, test pressure 265 kPa"),
    "S0": ("SN", "Named cargo: livestock"),
    "S1": ("SN", "Named cargo: automobiles"),
    "S2": ("SN", "Named cargo: live fish"),
    "R0": ("RE", "Refrigerated"),
    "R1": ("RT", "Refrigerated and heated"),
    "R2": ("RS", "Refrigerated, self-powered"),
    "R3": ("RS", "Refrigerated and heated, self-powered"),
    "H0": ("HR", "Refrigerated or heated, removable equipment outside"),
    "H1": ("HR", "Refrigerated or heated, removable equipment inside"),
    "H2": ("HR", "Refrigerated or heated, removable equipment outside"),
    "H5": ("HI", "Insulated"),
    "H6": ("HI", "Insulated"),
    "U0": ("UT", "Open top, openings at one or both ends"),
    "U1": ("UT", "Open top, removable top members in end frames"),
    "U2": ("UT", "Open top, openings at ends and sides"),
    "U3": ("UT", "Open top, openings at ends and sides, removable top members"),
    "U4": ("UT", "Open top, openings at ends, partial side openings"),
    "U5": ("UT", "Open top, complete fixed side and end walls"),
    "P0": ("PL", "Platform"),
    "P1": ("PF", "Flat rack, two complete fixed ends"),
    "P2": ("PF", "Flat rack, fixed posts"),
    "P3": ("PC", "Flat rack, folding complete end structure"),
    "P4": ("PC", "Flat rack, folding posts"),
    "P5": ("PS", "Open top, open end (skeletal)"),
    "T0": ("TN", "Tank, non-dangerous liquids, 45 kPa"),
    "T1": ("TN", "Tank, non-dangerous liquids, 150 kPa"),
    "T2": ("TN", "Tank, non-dangerous liquids, 265 kPa"),
    "T3": ("TD", "Tank, dangerous liquids, 150 kPa"),
    "T4": ("TD", "Tank, dangerous liquids, 265 kPa"),
    "T5": ("TD", "Tank, dangerous liquids, 400 kPa"),
    "T6": ("TD", "Tank, dangerous liquids, 600 kPa"),
    "T7": ("TG", "Tank, gases, 910 kPa"),
    "T8": ("TG", "Tank, gases, 2200 kPa"),
    "T9": ("TG", "Tank, gases, pressure to be decided"),
    "A0": ("AS", "Air/surface container"),
}

# Trade shorthand seen on bookings and BLs -> ISO code. Only unambiguous aliases.
ALIASES: Final[dict[str, str]] = {
    "20GP": "22G1",
    "20DV": "22G1",
    "20DC": "22G1",
    "20ST": "22G1",
    "40GP": "42G1",
    "40DV": "42G1",
    "40DC": "42G1",
    "40ST": "42G1",
    "40HC": "45G1",
    "40HQ": "45G1",
    "45HC": "L5G1",
    "45HQ": "L5G1",
    "20RF": "22R1",
    "20RE": "22R1",
    "40RF": "42R1",
    "40RH": "45R1",
    "40HR": "45R1",
    "20OT": "22U1",
    "40OT": "42U1",
    "20FR": "22P1",
    "40FR": "42P1",
    "20TK": "22T1",
}


@dataclass(frozen=True, slots=True)
class ContainerType:
    code: str
    length: str
    height: str
    group: str
    description: str
    teu: Decimal

    @property
    def is_reefer(self) -> bool:
        return self.code[2] in "RH" and self.code[2:] not in ("H5", "H6")

    @property
    def is_high_cube(self) -> bool:
        return self.code[1] in "56"


def describe_container_type(code: str) -> ContainerType | None:
    """Decode an ISO size/type code (or an unambiguous alias like 40HC); None if unknown."""
    c = ALIASES.get(_SEPARATORS.sub("", code).upper(), _SEPARATORS.sub("", code).upper())
    if len(c) != 4:
        return None
    length, height, kind = LENGTH_CODES.get(c[0]), HEIGHT_CODES.get(c[1]), TYPE_CODES.get(c[2:])
    if length is None or height is None or kind is None:
        return None
    return ContainerType(
        code=c,
        length=length[0],
        height=height,
        group=kind[0],
        description=f"{length[0]} {height}: {kind[1]}",
        teu=length[1],
    )


def validate_container_type(raw: str) -> Result[ContainerType]:
    cleaned = _SEPARATORS.sub("", raw).upper()
    if not cleaned:
        return failed(ValidationCode.REQUIRED, field="Container type")
    if len(cleaned) != 4 or not cleaned.isalnum():
        return failed(ValidationCode.CONTAINER_TYPE_FORMAT)
    described = describe_container_type(cleaned)
    if described is None:
        return failed(ValidationCode.CONTAINER_TYPE_UNKNOWN, code=cleaned)
    return passed(described)
