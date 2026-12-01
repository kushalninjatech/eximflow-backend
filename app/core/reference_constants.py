"""Value sets for the global reference data (ports, Incoterms, units, containers, HS).

Each mirrors a `CHECK` constraint in migration 0002 (ADR 0006: no Postgres enums).
"""

from __future__ import annotations

from enum import StrEnum


class PortFunction(StrEnum):
    """UN/LOCODE function classifier positions we expose (Rec 16: 1 port, 2 rail, 3 road, 4 airport,
    6 multimodal / inland clearance depot)."""

    SEAPORT = "seaport"
    RAIL = "rail"
    ROAD = "road"
    AIRPORT = "airport"
    ICD = "icd"


class CoordinatesSource(StrEnum):
    UNLOCODE = "unlocode"
    GEONAMES = "geonames"
    EXIMFLOW = "eximflow"


class IncotermTransportScope(StrEnum):
    ANY = "any"
    SEA_ONLY = "sea_only"


class IncotermPlaceType(StrEnum):
    PLACE_OF_DELIVERY = "place_of_delivery"
    PLACE_OF_DESTINATION = "place_of_destination"
    PORT_OF_SHIPMENT = "port_of_shipment"
    PORT_OF_DESTINATION = "port_of_destination"


class UnitKind(StrEnum):
    WEIGHT = "weight"
    VOLUME = "volume"
    LENGTH = "length"
    AREA = "area"
    COUNT = "count"
    PACKAGING = "packaging"


class ContainerTypeGroup(StrEnum):
    GENERAL = "general"
    REEFER = "reefer"
    OPEN_TOP = "open_top"
    FLAT_RACK = "flat_rack"
    TANK = "tank"
    VENTILATED = "ventilated"
    BULK = "bulk"


class HsLevel(StrEnum):
    SECTION = "section"
    CHAPTER = "chapter"
    HEADING = "heading"


def check_in(column: str, values: type[StrEnum]) -> str:
    """SQL for `CHECK (column IN (...))` from a StrEnum. Values are our own constants, not input."""
    quoted = ", ".join(f"'{v.value}'" for v in values)
    return f"{column} IN ({quoted})"
