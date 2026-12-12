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


def test_ac1_zone_from_coordinates() -> None:
    assert coordinates_time_zone(33.74, -118.26, "US") == "America/Los_Angeles"


def test_a_port_with_coordinates_but_no_stored_zone_uses_the_country_zone_inexactly() -> None:
    # Derivation from coordinates happens only in the seed; the request path never loads the index.
    assert port_time_zone(_port("USLAX", "33.74", "-118.26")) == (COUNTRY_TIME_ZONES["US"], False)


def test_a_stored_zone_wins() -> None:
    port = _port("USLAX", "33.74", "-118.26", time_zone="America/Phoenix")
    assert port_time_zone(port) == ("America/Phoenix", True)


def test_ac2_no_coordinates_falls_back_to_the_country_zone_inexactly() -> None:
    assert port_time_zone(_port("USXXX", None, None)) == (COUNTRY_TIME_ZONES["US"], False)


def test_ac2_unknown_country_without_coordinates_is_utc_inexact() -> None:
    assert port_time_zone(_port("ZZXXX", None, None)) == ("UTC", False)


def test_a_point_just_offshore_uses_the_country_zone_not_an_ocean_zone() -> None:
    # AUCHV is listed off the Kimberley coast (Western Australia); the probe must stay in Australia.
    assert coordinates_time_zone(-12.11667, 125.01667, "AU") == "Australia/Perth"


def test_a_sea_point_never_resolves_to_another_countrys_zone() -> None:
    # Suez Canal and NEOM are in Egypt / Saudi Arabia, not Turkey / Egypt.
    assert coordinates_time_zone(30.0, 32.57, "EG") == "Africa/Cairo"
    assert coordinates_time_zone(27.95, 35.3, "SA") == "Asia/Riyadh"


def test_bad_coordinates_in_another_country_fall_back_to_the_country_zone() -> None:
    # UN/LOCODE lists Xiamen (CN) at a point inside Taiwan.
    assert coordinates_time_zone(24.48, 118.08, "CN") == "Asia/Shanghai"
