"""The seven APAC skeleton packs (#25): identity only, registered, cited."""

from __future__ import annotations

import pytest

from app.packs.registry import get_pack

# code: (currency, fiscal-year start month, research file fragment, tariff digit counts)
EXPECTED = {
    "HK": ("HKD", 4, "east-asia-oceania.md", (8,)),
    "TW": ("TWD", 1, "east-asia-oceania.md", (10, 11)),
    "SG": ("SGD", 1, "asean.md", (8,)),
    "MY": ("MYR", 1, "asean.md", (10,)),
    "PH": ("PHP", 1, "asean.md", (8,)),
    "LK": ("LKR", 4, "south-asia.md", (8,)),
    "AU": ("AUD", 7, "east-asia-oceania.md", (8, 10)),
}


@pytest.mark.parametrize("code", EXPECTED)
def test_ac1_resolves_and_identity(code: str) -> None:
    currency, month, _, digits = EXPECTED[code]
    pack = get_pack(code)
    assert pack.code == code
    assert pack.default_currency == currency
    assert pack.fiscal_year_start_month == month
    assert pack.tariff.import_digits == digits
    assert get_pack(code.lower()) is pack


@pytest.mark.parametrize("code", EXPECTED)
def test_ac4_sources_cited(code: str) -> None:
    research = EXPECTED[code][2]
    sources = get_pack(code).sources
    assert any(f"docs/product/research/global/{research}" in s for s in sources)
    # the research file plus at least one official tariff site
    assert len(sources) >= 2
    assert all(s.startswith("https://") for s in sources)
