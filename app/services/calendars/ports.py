"""The time zone a port keeps its clocks in (ADR 0280).

`ports.time_zone` is filled by the reference seed from the UN/LOCODE coordinates. A port without
coordinates has none, and callers fall back to one zone for the whole country, which is only
approximate for countries that span several zones. Pure: no DB, no clock.
"""

from __future__ import annotations

from functools import lru_cache

from timezonefinder import TimezoneFinder

from app.core.delivery import COUNTRY_TIME_ZONES
from app.models.reference import Port

_FALLBACK_ZONE = "UTC"


@lru_cache(maxsize=1)
def _finder() -> TimezoneFinder:
    # Loading the polygon index takes a moment; do it once per process, and only when needed.
    return TimezoneFinder()


# Degrees to step outwards from a point that lands in the sea, up to about 330 km.
_PROBE_STEPS = (0.05, 0.1, 0.2, 0.4, 0.7, 1.0, 1.5, 2.0, 3.0)
_PROBE_DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def coordinates_time_zone(latitude: float, longitude: float, country_code: str) -> str:
    """The IANA zone at a point. UN/LOCODE coordinates are approximate, so a port can sit a little
    off the coast, where the data has only an `Etc/GMT±n` ocean zone (no daylight saving, wrong for
    the port). Then the nearest land zone within about 330 km wins, then the country's zone."""
    finder = _finder()
    if zone := finder.timezone_at_land(lat=latitude, lng=longitude):
        return zone
    for step in _PROBE_STEPS:
        for dlat, dlng in _PROBE_DIRECTIONS:
            lat = max(-90.0, min(90.0, latitude + dlat * step))
            lng = (longitude + dlng * step + 180.0) % 360.0 - 180.0
            if zone := finder.timezone_at_land(lat=lat, lng=lng):
                return zone
    return (
        COUNTRY_TIME_ZONES.get(country_code.upper())
        or finder.timezone_at(lat=latitude, lng=longitude)
        or _FALLBACK_ZONE
    )


def port_time_zone(port: Port) -> tuple[str, bool]:
    """`(zone, exact)`. `exact` is False when the zone is the country's, not the port's own."""
    if port.time_zone:
        return port.time_zone, True
    if port.latitude is not None and port.longitude is not None:
        zone = coordinates_time_zone(float(port.latitude), float(port.longitude), port.country_code)
        return zone, True
    return COUNTRY_TIME_ZONES.get(port.country_code.upper(), _FALLBACK_ZONE), False
