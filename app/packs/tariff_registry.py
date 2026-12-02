"""Which countries' packs carry tariff-line data (ADR 0084). One line per pack that has it."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from app.packs.cn.tariff import DATA as CN_DATA
from app.packs.in_.tariff import DATA as IN_DATA
from app.packs.tariff import TariffData

TARIFF_DATA: Final[Mapping[str, TariffData]] = MappingProxyType(
    {d.country: d for d in (IN_DATA, CN_DATA)}
)


def tariff_data(country: str | None) -> TariffData | None:
    """The pack's tariff-line data for an ISO country, or None when the pack has none."""
    if not country:
        return None
    return TARIFF_DATA.get(country.strip().upper())
