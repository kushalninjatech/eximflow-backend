"""AC1/AC2 on the seed files: every port with coordinates gets an IANA zone; none without."""

from __future__ import annotations

from functools import cache
from zoneinfo import ZoneInfo

import pytest

from app.seed.reference import DATASETS, PortRow, read_rows

PORTS = next(ds for ds in DATASETS if ds.filename == "ports.csv")


@cache
def _records() -> dict[str, dict[str, object]]:
    return {str(r.key()[0]): r.to_record() for r in read_rows(PORTS)}


@pytest.mark.parametrize(
    ("code", "zone"),
    [
        ("USLAX", "America/Los_Angeles"),
        ("USNYC", "America/New_York"),
        ("INNSA", "Asia/Kolkata"),
        ("AUPER", "Australia/Perth"),
        ("BRMAO", "America/Manaus"),
    ],
)
def test_ac1_known_ports_get_their_own_zone(code: str, zone: str) -> None:
    assert _records()[code]["time_zone"] == zone


def test_ac1_every_port_with_coordinates_has_a_valid_zone() -> None:
    with_coords = [r for r in _records().values() if r["latitude"] is not None]
    assert len(with_coords) > 5000
    for r in with_coords:
        zone = r["time_zone"]
        assert isinstance(zone, str), r["unlocode"]
        ZoneInfo(zone)  # raises if it is not an IANA zone
        assert not zone.startswith("Etc/"), (r["unlocode"], zone)


def test_ac2_a_port_without_coordinates_has_no_zone() -> None:
    row = PortRow.model_validate(
        {
            "unlocode": "USXXX",
            "name": "Nowhere",
            "name_ascii": "Nowhere",
            "country_code": "US",
            "subdivision": "",
            "function_code": "1-------",
            "iata_code": "",
            "status": "AI",
            "latitude": "",
            "longitude": "",
            "coordinates_source": "",
        }
    )
    assert row.to_record()["time_zone"] is None
