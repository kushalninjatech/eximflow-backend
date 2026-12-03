"""Every pack is complete and internally consistent.

Every registered pack passes the identity checks (code, name, currency, fiscal year, HS-6+ tariff
digits, https sources). The full content checks (declarations both ways, tax ids, programmes,
customs systems) apply to today's packs and to any pack whose tier is Deep (`pack_baseline`); a
pack below Deep (a skeleton, or one still being built ticket by ticket) may lack them.
"""

from __future__ import annotations

import itertools
import re
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import ChecksumStatus, CountryPack
from app.packs.registry import get_pack, has_deep_pack, list_packs
from app.packs.tariff_registry import TARIFF_DATA
from app.validators.iso import is_country, validate_currency
from tests.packs.pack_baseline import CURRENT_FULL, full_content, states_no_incentive

PACKS = list_packs()
IDS = [p.code for p in PACKS]


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_identity(pack: CountryPack) -> None:
    assert pack.code == "_global" or pack.code == "EU" or is_country(pack.code)
    assert pack.name


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_currency_is_iso_4217(pack: CountryPack) -> None:
    assert validate_currency(pack.default_currency).ok


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_fiscal_year_month(pack: CountryPack) -> None:
    assert 1 <= pack.fiscal_year_start_month <= 12


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_tariff_digits_extend_hs6(pack: CountryPack) -> None:
    for direction in TradeDirection:
        digits = pack.tariff.digits_for(direction)
        assert digits
        assert all(6 <= d <= 13 for d in digits)
        code = "8471300000123"
        for d in digits:
            assert pack.validate_tariff_code(code[:d], direction).ok


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_declarations_cover_both_directions(pack: CountryPack) -> None:
    if pack.code == "_global" or full_content(pack):
        for direction in TradeDirection:
            assert pack.declarations_for(direction), (pack.code, direction)
    codes = [d.code for d in pack.declarations]
    assert len(codes) == len(set(codes))
    assert all(re.fullmatch(r"[A-Z0-9_]+", c) for c in codes)


NATIONAL = [p for p in PACKS if p.code != "_global"]


@pytest.mark.parametrize("pack", NATIONAL, ids=[p.code for p in NATIONAL])
def test_every_pack_cites_https_sources(pack: CountryPack) -> None:
    assert pack.sources
    assert all(s.startswith("https://") for s in pack.sources)


@pytest.mark.parametrize("pack", NATIONAL, ids=[p.code for p in NATIONAL])
def test_deep_packs_have_tax_ids_incentives_systems_and_sources(pack: CountryPack) -> None:
    if full_content(pack):
        assert pack.tax_ids
        # A new Deep pack may state that the country has no export incentive (ADR 0300).
        assert pack.incentive_programs or (
            pack.code not in CURRENT_FULL and states_no_incentive(pack)
        )
        assert pack.customs_systems
    codes = [t.code for t in pack.tax_ids]
    assert len(codes) == len(set(codes))
    assert all(re.fullmatch(r"[A-Z0-9_]+", c) for c in codes)
    assert all(t.hint and t.name for t in pack.tax_ids)


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_tax_id_validators_are_total(pack: CountryPack) -> None:
    """Never raise, whatever the input."""
    for t in pack.tax_ids:
        for junk in ["", " ", "x", "0" * 40, "ÑÑÑ", "١٢٣", "-/.", "A" * 20, "\x00"]:
            r = t.validate(junk)
            assert r.ok or r.code is not None


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_copy_never_says_agent(pack: CountryPack) -> None:
    texts = [pack.name, *pack.notes, *(d.name for d in pack.declarations),
             *(i.name for i in pack.incentive_programs), *(t.name for t in pack.tax_ids)]  # fmt: skip
    assert not any(re.search(r"\bagents?\b", t, re.IGNORECASE) for t in texts)
    assert not any("TODO" in t for t in texts)


def test_checksum_statuses_are_declared() -> None:
    statuses = {t.checksum for p in PACKS for t in p.tax_ids}
    assert statuses == set(ChecksumStatus)


@pytest.mark.parametrize(
    ("code", "currency", "fy", "digits"),
    [
        ("IN", "INR", 4, (8,)),
        ("AE", "AED", 1, (8, 12)),
        ("EU", "EUR", 1, (10,)),
        ("US", "USD", 1, (10,)),
        ("CA", "CAD", 1, (10,)),
        ("MX", "MXN", 1, (10,)),
        ("CN", "CNY", 1, (10, 13)),
        ("VN", "VND", 1, (8,)),
        ("ID", "IDR", 1, (8,)),
        ("TH", "THB", 1, (8, 11)),
        ("BD", "BDT", 7, (8,)),
        ("KR", "KRW", 1, (10,)),
        ("JP", "JPY", 4, (9, 10)),
        ("ZA", "ZAR", 3, (8, 9)),
        ("KE", "KES", 1, (8,)),
        ("NG", "NGN", 1, (10,)),
        ("EG", "EGP", 1, (8, 10)),
        ("MA", "MAD", 1, (10,)),
        ("_global", "USD", 1, (6,)),
    ],
)
def test_pack_facts(code: str, currency: str, fy: int, digits: tuple[int, ...]) -> None:
    pack = next(p for p in PACKS if p.code == code)
    assert pack.default_currency == currency
    assert pack.fiscal_year_start_month == fy
    assert pack.tariff.import_digits == digits


@pytest.mark.parametrize(
    ("code", "export_digits", "export_name"),
    [
        ("EU", (8,), "Combined Nomenclature"),
        ("US", (10,), "Schedule B"),
        ("CA", (8,), "Canadian Export Classification"),
    ],
)
def test_export_schedules(code: str, export_digits: tuple[int, ...], export_name: str) -> None:
    pack = next(p for p in PACKS if p.code == code)
    assert pack.tariff.digits_for(TradeDirection.EXPORT) == export_digits
    assert pack.tariff.name_for(TradeDirection.EXPORT) == export_name


def test_global_pack_rejects_national_chapters() -> None:
    g = next(p for p in PACKS if p.code == "_global")
    assert not g.validate_tariff_code("980100").ok
    us = next(p for p in PACKS if p.code == "US")
    assert us.validate_tariff_code("9801001012").ok


# ------------------------------------------------------------------ effective-dated data (ADR 0105/0126)


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_parameters_are_dated_sourced_and_unique(pack: CountryPack) -> None:
    keys = [p.key for p in pack.parameters]
    assert len(keys) == len(set(keys))
    for p in pack.parameters:
        assert re.fullmatch(r"[a-z][a-z0-9_]{2,63}", p.key), p.key
        assert p.label.strip()
        assert p.value.strip()
        assert p.sources
        assert all(s.startswith("https://") for s in p.sources)
        if p.effective_from and p.effective_to:
            assert p.effective_from <= p.effective_to
        assert not re.search(r"\bagents?\b|TODO", f"{p.label} {p.applies_to or ''}", re.IGNORECASE)


@pytest.mark.parametrize("pack", PACKS, ids=IDS)
def test_realisation_periods_never_overlap(pack: CountryPack) -> None:
    scheme = pack.realisation
    periods = scheme.periods if scheme else ()
    for currency in {p.currency for p in periods}:
        spans = sorted(
            (p.effective_from or date.min, p.effective_to or date.max)
            for p in periods
            if p.currency == currency
        )
        for (_, end), (start, _) in itertools.pairwise(spans):
            assert end < start, (pack.code, currency)
    assert all(s.startswith("https://") for p in periods for s in p.sources)


def test_tariff_data_belongs_to_a_deep_pack() -> None:
    for country, data in TARIFF_DATA.items():
        assert data.country == country
        assert has_deep_pack(country)
        assert get_pack(country).code == country
