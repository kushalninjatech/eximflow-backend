"""The dated list of restricted jurisdictions in the `_global` pack (ADR 0120)."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.copy import all_strings
from app.core.setup_constants import ScreeningAction
from app.packs._global.sanctions import (
    JURISDICTIONS,
    LIST_VERSION,
    refused_countries,
    screen_jurisdiction,
)
from app.services.screening_service import screen_location
from app.validators.data.iso3166 import COUNTRIES

ISO_CODES = {c.alpha2 for c in COUNTRIES}


def test_list_is_dated_sourced_and_well_formed() -> None:
    assert date(2026, 12, 1) <= LIST_VERSION
    codes = [j.code for j in JURISDICTIONS]
    assert len(codes) == len(set(codes))
    for j in JURISDICTIONS:
        assert j.country in ISO_CODES
        assert j.sources, j.code
        assert all(s.startswith("https://") for s in j.sources), j.code
        assert j.basis.endswith("."), j.code
        assert "agent" not in (j.name + j.basis).lower()
        if j.is_region:
            assert j.code.startswith(f"{j.country}-")
            assert j.aliases, j.code
        else:
            assert j.code == j.country


def test_comprehensive_programs_per_ofac_faq_10_are_refused() -> None:
    assert {"CU", "IR", "KP", "RU"} <= refused_countries()
    # Syria's program was revoked (EO 14312, from 1 July 2025): not on the list.
    assert screen_jurisdiction("SY") is None
    assert "SY" not in {j.country for j in JURISDICTIONS}


@pytest.mark.parametrize("country", ["cu", "IR", " kp ", "RU"])
def test_refused_countries(country: str) -> None:
    hit = screen_jurisdiction(country)
    assert hit is not None
    assert hit.action is ScreeningAction.REFUSE


@pytest.mark.parametrize("country", ["IN", "DE", "US", "AE", "CN", "UA", "ZZ", "", None])
def test_clear_countries(country: str | None) -> None:
    assert screen_jurisdiction(country) is None


@pytest.mark.parametrize(
    ("region", "city", "code", "action"),
    [
        ("Autonomous Republic of Crimea", None, "UA-43", ScreeningAction.REFUSE),
        ("Krým", None, "UA-43", ScreeningAction.REFUSE),
        ("UA-43", None, "UA-43", ScreeningAction.REFUSE),
        (None, "Sevastopol", "UA-40", ScreeningAction.REFUSE),
        ("Donetsk Oblast", "Kramatorsk", "UA-14", ScreeningAction.REVIEW),
        ("Luhanska oblast", None, "UA-09", ScreeningAction.REVIEW),
        ("Kherson", None, "UA-65", ScreeningAction.REVIEW),
        ("Zaporizhzhia Oblast", None, "UA-23", ScreeningAction.REVIEW),
    ],
)
def test_ukrainian_regions(
    region: str | None, city: str | None, code: str, action: ScreeningAction
) -> None:
    hit = screen_jurisdiction("UA", region=region, city=city)
    assert hit is not None
    assert (hit.code, hit.action) == (code, action)


@pytest.mark.parametrize(("region", "city"), [("Kyiv", "Kyiv"), ("Lviv Oblast", None)])
def test_other_ukrainian_regions_are_clear(region: str, city: str | None) -> None:
    assert screen_jurisdiction("UA", region=region, city=city) is None


def test_region_names_only_match_in_their_country() -> None:
    assert screen_jurisdiction("US", region="Crimea") is None


def test_aliases_match_whole_words_only() -> None:
    assert screen_jurisdiction("UA", region="Khersonesos Avenue") is None


def test_belarus_needs_a_person() -> None:
    hit = screen_jurisdiction("BY")
    assert hit is not None
    assert hit.action is ScreeningAction.REVIEW
    assert hit.verify


def test_location_takes_the_strongest_of_country_and_address() -> None:
    # A workspace in India whose registered address is in Cuba: refused.
    hit = screen_location("IN", {"country": "CU", "city": "Havana"})
    assert hit is not None
    assert hit.code == "CU"
    # Ukraine with a Crimean address: refused, the region wins over nothing.
    hit = screen_location("UA", {"country": "UA", "region": "Crimea"})
    assert hit is not None
    assert hit.action is ScreeningAction.REFUSE
    # Belarus (review) with an address in Russia (refuse): refusal wins.
    hit = screen_location("BY", {"country": "RU"})
    assert hit is not None
    assert hit.code == "RU"
    assert screen_location("IN", {"country": "IN", "region": "Crimea"}) is None
    assert screen_location("IN", None) is None


def test_copy_has_no_agent_and_names_the_jurisdiction() -> None:
    from app.core import copy

    text = copy.SETUP["jurisdiction_restricted"].format(jurisdiction="Cuba")
    assert "Cuba" in text
    assert not [s for s in all_strings() if "agent" in s.lower()]
