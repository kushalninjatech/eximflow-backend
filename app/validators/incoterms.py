"""Incoterms® 2020 rules and their named-place requirements (ICC publication 723E).

Any mode: EXW, FCA, CPT, CIP, DAP, DPU, DDP — named *place*.
Sea and inland waterway only: FAS, FOB (named port of shipment), CFR, CIF (named port of
destination).

The ICC's guidance notes say FOB/FAS/CFR/CIF are inappropriate for goods handed to the carrier in
containers at a terminal; FCA/CPT/CIP fit better. That is a warning, not an error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.result import Issue, Result, failed, issue, warning


class TransportMode(StrEnum):
    SEA = "sea"
    INLAND_WATERWAY = "inland_waterway"
    AIR = "air"
    ROAD = "road"
    RAIL = "rail"
    MULTIMODAL = "multimodal"


class PlaceKind(StrEnum):
    PLACE = "place"
    PORT_OF_SHIPMENT = "port_of_shipment"
    PORT_OF_DESTINATION = "port_of_destination"
    PLACE_OF_DESTINATION = "place_of_destination"


@dataclass(frozen=True, slots=True)
class IncotermRule:
    code: str
    name: str
    sea_only: bool
    place: PlaceKind
    seller_pays_main_carriage: bool
    seller_insures: bool
    any_mode_equivalent: str | None = None


INCOTERMS_2020: Final[dict[str, IncotermRule]] = {
    r.code: r
    for r in (
        IncotermRule("EXW", "Ex Works", False, PlaceKind.PLACE, False, False),
        IncotermRule("FCA", "Free Carrier", False, PlaceKind.PLACE, False, False),
        IncotermRule("CPT", "Carriage Paid To", False, PlaceKind.PLACE_OF_DESTINATION, True, False),
        IncotermRule(
            "CIP",
            "Carriage and Insurance Paid To",
            False,
            PlaceKind.PLACE_OF_DESTINATION,
            True,
            True,
        ),
        IncotermRule(
            "DAP", "Delivered at Place", False, PlaceKind.PLACE_OF_DESTINATION, True, False
        ),
        IncotermRule(
            "DPU", "Delivered at Place Unloaded", False, PlaceKind.PLACE_OF_DESTINATION, True, False
        ),
        IncotermRule(
            "DDP", "Delivered Duty Paid", False, PlaceKind.PLACE_OF_DESTINATION, True, False
        ),
        IncotermRule(
            "FAS", "Free Alongside Ship", True, PlaceKind.PORT_OF_SHIPMENT, False, False, "FCA"
        ),
        IncotermRule("FOB", "Free on Board", True, PlaceKind.PORT_OF_SHIPMENT, False, False, "FCA"),
        IncotermRule(
            "CFR", "Cost and Freight", True, PlaceKind.PORT_OF_DESTINATION, True, False, "CPT"
        ),
        IncotermRule(
            "CIF",
            "Cost, Insurance and Freight",
            True,
            PlaceKind.PORT_OF_DESTINATION,
            True,
            True,
            "CIP",
        ),
    )
}

# Terms dropped from earlier editions -> the 2020 rule to use instead.
LEGACY_TERMS: Final[dict[str, str]] = {
    "DAT": "DPU",  # Incoterms 2010
    "DDU": "DAP",  # Incoterms 2000
    "DAF": "DAP",
    "DES": "DAP",
    "DEQ": "DPU",
    "C&F": "CFR",
    "CNF": "CFR",
}

_SEA_MODES = frozenset({TransportMode.SEA, TransportMode.INLAND_WATERWAY})
_PARSE_RE = re.compile(
    r"^\s*(?P<term>C&F|[A-Z]{3})\b[\s,:-]*(?P<place>.*?)"
    r"\s*(?:\(?\s*INCOTERMS?\s*(?:®|\(R\))?\s*(?P<version>\d{4})\s*\)?)?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class IncotermUse:
    term: str
    named_place: str | None
    version: str | None = None


def parse_incoterm(text: str) -> IncotermUse | None:
    """'CIF Rotterdam Incoterms® 2020' -> IncotermUse('CIF', 'Rotterdam', '2020')."""
    m = _PARSE_RE.match(text)
    if not m:
        return None
    place = m.group("place").strip(" ,") or None
    return IncotermUse(m.group("term").upper(), place, m.group("version"))


def validate_incoterm(
    term: str,
    named_place: str | None = None,
    *,
    mode: TransportMode | None = None,
    place_is_port: bool | None = None,
    containerised: bool = False,
    require_place: bool = True,
) -> Result[IncotermRule]:
    """Check an Incoterms 2020 rule against its named place and the transport mode.

    `place_is_port` is the caller's knowledge (e.g. from the UN/LOCODE function codes) of whether
    the named place is a port; None means unknown and skips that check.
    """
    code = term.strip().upper()
    if not code:
        return failed(ValidationCode.REQUIRED, field="Incoterm")
    if code in LEGACY_TERMS:
        return failed(ValidationCode.INCOTERM_LEGACY, term=code, replacement=LEGACY_TERMS[code])
    rule = INCOTERMS_2020.get(code)
    if rule is None:
        return failed(ValidationCode.INCOTERM_UNKNOWN, term=code)

    issues: list[Issue] = []
    if require_place and not (named_place and named_place.strip()):
        issues.append(issue(ValidationCode.INCOTERM_PLACE_REQUIRED, term=code))
    if rule.sea_only:
        if mode is not None and mode not in _SEA_MODES:
            issues.append(
                issue(
                    ValidationCode.INCOTERM_SEA_ONLY,
                    term=code,
                    replacement=rule.any_mode_equivalent,
                    mode=mode.value.replace("_", " "),
                )
            )
        if place_is_port is False:
            issues.append(issue(ValidationCode.INCOTERM_PORT_REQUIRED, term=code))
        if containerised:
            issues.append(
                warning(
                    ValidationCode.INCOTERM_CONTAINER_HINT,
                    term=code,
                    replacement=rule.any_mode_equivalent,
                )
            )
    return Result(value=rule, issues=tuple(issues))


def includes_main_carriage(term: str) -> bool:
    rule = INCOTERMS_2020.get(term.strip().upper())
    return bool(rule and rule.seller_pays_main_carriage)


def includes_insurance(term: str) -> bool:
    rule = INCOTERMS_2020.get(term.strip().upper())
    return bool(rule and rule.seller_insures)
