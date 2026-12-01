"""Every pack is complete and internally consistent."""

from __future__ import annotations

import re

import pytest

from app.core.constants import TradeDirection
from app.packs.base import ChecksumStatus, CountryPack
from app.packs.registry import list_packs
from app.validators.iso import is_country, validate_currency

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
    for direction in TradeDirection:
        assert pack.declarations_for(direction), (pack.code, direction)
    codes = [d.code for d in pack.declarations]
    assert len(codes) == len(set(codes))
    assert all(re.fullmatch(r"[A-Z0-9_]+", c) for c in codes)


@pytest.mark.parametrize("pack", [p for p in PACKS if p.code != "_global"], ids=IDS[1:])
def test_deep_packs_have_tax_ids_incentives_systems_and_sources(pack: CountryPack) -> None:
    assert pack.tax_ids
    assert pack.incentive_programs
    assert pack.customs_systems
    assert pack.sources
    assert all(s.startswith("https://") for s in pack.sources)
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
