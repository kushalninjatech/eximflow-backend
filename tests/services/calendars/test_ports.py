from __future__ import annotations

from decimal import Decimal

from app.core.delivery import COUNTRY_TIME_ZONES
from app.models.reference import Port
from app.services.calendars.ports import coordinates_time_zone, port_time_zone


def _port(code: str, lat: str | None, lng: str | None, **over: object) -> Port:
    return Port(
        unlocode=code,
        country_code=code[:2],
        latitude=Decimal(lat) if lat else None,
        longitude=Decimal(lng) if lng else None,
        **over,
    )


def test_ac1_zone_from_coordinates_is_exact() -> None:
    assert port_time_zone(_port("USLAX", "33.74", "-118.26")) == ("America/Los_Angeles", True)


def test_a_stored_zone_wins() -> None:
    port = _port("USLAX", "33.74", "-118.26", time_zone="America/Phoenix")
    assert port_time_zone(port) == ("America/Phoenix", True)


def test_ac2_no_coordinates_falls_back_to_the_country_zone_inexactly() -> None:
    assert port_time_zone(_port("USXXX", None, None)) == (COUNTRY_TIME_ZONES["US"], False)


def test_ac2_unknown_country_without_coordinates_is_utc_inexact() -> None:
    assert port_time_zone(_port("ZZXXX", None, None)) == ("UTC", False)


def test_a_point_just_offshore_uses_the_country_zone_not_an_ocean_zone() -> None:
    # AUCHV is listed a little off the coast; the ocean zone Etc/GMT-8 has no daylight saving.
    zone = coordinates_time_zone(-20.0, 118.0, "AU")
    assert not zone.startswith("Etc/")
