"""Dangerous goods: UN number, hazard class and packing group consistency.

The authoritative list is the IMDG Code Dangerous Goods List (chapter 3.2), which is licensed; it
is injected through `DgTable`. `SAMPLE_DG_TABLE` is a small illustrative table for tests and
demos only and must never be used to clear a real shipment.

Hazard classes: 1.1-1.6 (optionally with a compatibility group letter, e.g. 1.4S), 2.1-2.3, 3,
4.1-4.3, 5.1-5.2, 6.1-6.2, 7, 8, 9. Packing groups I/II/III. Without a table entry, classes 1, 2,
5.2, 6.2 and 7 never take a packing group.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from app.validators.codes import ValidationCode
from app.validators.result import Issue, Result, failed, issue, passed

_UN_RE = re.compile(r"^(?:UN)?\s*-?\s*(\d{4})$")
_CLASS_RE = re.compile(r"^(1\.[1-6][ABCDEFGHJKLNS]?|2\.[1-3]|3|4\.[1-3]|5\.[12]|6\.[12]|7|8|9)$")
_ROMAN = {"I": "I", "II": "II", "III": "III", "1": "I", "2": "II", "3": "III"}
NO_PACKING_GROUP_CLASSES: Final[frozenset[str]] = frozenset({"1", "2", "5.2", "6.2", "7"})


@dataclass(frozen=True, slots=True)
class DgEntry:
    un_number: str  # "UN1263"
    proper_shipping_name: str
    hazard_class: str  # primary class/division, e.g. "3", "2.1", "1.4S"
    packing_groups: frozenset[str]  # empty when the entry has no packing group
    subsidiary_risks: tuple[str, ...] = ()


class DgTable(Protocol):
    def lookup(self, un_number: str) -> Sequence[DgEntry]: ...


class InMemoryDgTable:
    def __init__(self, entries: Iterable[DgEntry]) -> None:
        self._by_un: dict[str, list[DgEntry]] = {}
        for e in entries:
            self._by_un.setdefault(e.un_number, []).append(e)

    def lookup(self, un_number: str) -> Sequence[DgEntry]:
        return tuple(self._by_un.get(un_number, ()))


def _pg(*groups: str) -> frozenset[str]:
    return frozenset(groups)


# Illustrative only (see module docstring).
SAMPLE_DG_TABLE: Final[InMemoryDgTable] = InMemoryDgTable(
    [
        DgEntry("UN1005", "AMMONIA, ANHYDROUS", "2.3", _pg(), ("8",)),
        DgEntry("UN1090", "ACETONE", "3", _pg("II")),
        DgEntry("UN1203", "MOTOR SPIRIT", "3", _pg("II")),
        DgEntry("UN1263", "PAINT", "3", _pg("I", "II", "III")),
        DgEntry("UN1428", "SODIUM", "4.3", _pg("I")),
        DgEntry("UN1789", "HYDROCHLORIC ACID", "8", _pg("II", "III")),
        DgEntry("UN1830", "SULPHURIC ACID", "8", _pg("II")),
        DgEntry("UN1942", "AMMONIUM NITRATE", "5.1", _pg("III")),
        DgEntry("UN1950", "AEROSOLS, flammable", "2.1", _pg()),
        DgEntry("UN1950", "AEROSOLS, non-flammable", "2.2", _pg()),
        DgEntry("UN2794", "BATTERIES, WET, FILLED WITH ACID", "8", _pg()),
        DgEntry("UN2814", "INFECTIOUS SUBSTANCE, AFFECTING HUMANS", "6.2", _pg()),
        DgEntry("UN2908", "RADIOACTIVE MATERIAL, EXCEPTED PACKAGE - EMPTY PACKAGING", "7", _pg()),
        DgEntry("UN3077", "ENVIRONMENTALLY HAZARDOUS SUBSTANCE, SOLID, N.O.S.", "9", _pg("III")),
        DgEntry("UN3480", "LITHIUM ION BATTERIES", "9", _pg()),
        DgEntry("UN0336", "FIREWORKS", "1.4G", _pg()),
    ]
)


def normalize_un_number(raw: str) -> Result[str]:
    """'1263' / 'UN 1263' / 'un-1263' -> 'UN1263'."""
    m = _UN_RE.match(raw.strip().upper())
    if not m or m.group(1) == "0000":
        return failed(ValidationCode.UN_NUMBER_FORMAT)
    return passed(f"UN{m.group(1)}")


def normalize_hazard_class(raw: str) -> Result[str]:
    """'Class 3' / '2.1' / '1.4s' -> canonical class."""
    v = re.sub(r"^(CLASS|DIV(ISION)?\.?)\s*", "", raw.strip().upper()).strip()
    if not _CLASS_RE.match(v):
        return failed(ValidationCode.DG_CLASS_FORMAT, value=raw.strip())
    return passed(v)


def normalize_packing_group(raw: str) -> Result[str]:
    """'PG II' / '2' / 'ii' -> 'II'."""
    v = re.sub(r"^(PG|PACKING\s+GROUP)\s*", "", raw.strip().upper()).strip()
    if v not in _ROMAN:
        return failed(ValidationCode.PACKING_GROUP_FORMAT)
    return passed(_ROMAN[v])


def _class_matches(entry_class: str, given: str) -> bool:
    """'1.4' matches '1.4G'; otherwise exact. Class '2' never matches a division."""
    return entry_class == given or (len(given) == 3 and entry_class.startswith(given))


def _division(hazard_class: str) -> str:
    """'1.4G' -> '1'; '2.1' -> '2'; '5.2' -> '5.2' (5.2 and 6.2 differ from 5.1/6.1)."""
    if hazard_class in ("5.2", "6.2"):
        return hazard_class
    return hazard_class.split(".")[0]


@dataclass(frozen=True, slots=True)
class DgDeclaration:
    un_number: str
    hazard_class: str
    packing_group: str | None


def check_dg_consistency(
    un_number: str,
    hazard_class: str,
    packing_group: str | None,
    table: DgTable | None = None,
) -> Result[DgDeclaration]:
    """UN number ↔ class ↔ packing group. Without a table only formats and the generic
    no-packing-group classes are checked."""
    un = normalize_un_number(un_number)
    cls = normalize_hazard_class(hazard_class)
    pg = normalize_packing_group(packing_group) if packing_group and packing_group.strip() else None
    format_issues = [*un.issues, *cls.issues, *(pg.issues if pg else ())]
    if format_issues or un.value is None or cls.value is None:
        return Result(value=None, issues=tuple(format_issues))
    pg_value = pg.value if pg else None
    decl = DgDeclaration(un.value, cls.value, pg_value)

    if table is None:
        if pg_value and _division(cls.value) in NO_PACKING_GROUP_CLASSES:
            return failed(
                ValidationCode.DG_PACKING_GROUP_NOT_APPLICABLE,
                decl,
                un_number=un.value,
                dg_class=cls.value,
            )
        return passed(decl)

    entries = table.lookup(un.value)
    if not entries:
        return failed(ValidationCode.DG_UNKNOWN_UN_NUMBER, decl, un_number=un.value)
    by_class = [e for e in entries if _class_matches(e.hazard_class, cls.value)]
    if not by_class:
        expected = " or ".join(sorted({e.hazard_class for e in entries}))
        return failed(
            ValidationCode.DG_CLASS_MISMATCH,
            decl,
            un_number=un.value,
            expected=expected,
            actual=cls.value,
        )
    allowed = frozenset().union(*(e.packing_groups for e in by_class))
    problem: Issue | None = None
    if not allowed and pg_value:
        problem = issue(
            ValidationCode.DG_PACKING_GROUP_NOT_APPLICABLE, un_number=un.value, dg_class=cls.value
        )
    elif allowed and not pg_value:
        problem = issue(
            ValidationCode.DG_PACKING_GROUP_REQUIRED,
            un_number=un.value,
            expected=_or(allowed),
        )
    elif allowed and pg_value not in allowed:
        problem = issue(
            ValidationCode.DG_PACKING_GROUP_MISMATCH,
            un_number=un.value,
            expected=_or(allowed),
            actual=pg_value,
        )
    return Result(value=decl, issues=(problem,) if problem else ())


def _or(groups: frozenset[str]) -> str:
    order = {"I": 1, "II": 2, "III": 3}
    return " or ".join(sorted(groups, key=order.__getitem__))
