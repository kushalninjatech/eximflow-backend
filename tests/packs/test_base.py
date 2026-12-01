"""CountryPack behaviour and tax-id helper flow."""

from __future__ import annotations

import dataclasses
import re

import pytest

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    TariffSchedule,
    TaxIdType,
    check_tax_id,
    first_valid,
    normalize_tax_id,
)
from app.packs.registry import get_pack
from app.validators.codes import ValidationCode
from app.validators.result import Result

FIVE = re.compile(r"\d{5}")


def _sum_is_even(v: str) -> bool:
    return sum(int(c) for c in v) % 2 == 0


def test_check_tax_id_flow() -> None:
    kw = {"name": "Test id", "hint": "5 digits", "pattern": FIVE}
    assert check_tax_id(" 12-3.4/5 ", **kw).value == "12345"  # type: ignore[arg-type]
    assert check_tax_id("", **kw).code is ValidationCode.REQUIRED  # type: ignore[arg-type]
    r = check_tax_id("1234", **kw)  # type: ignore[arg-type]
    assert r.code is ValidationCode.TAX_ID_FORMAT
    assert r.message == "This Test id is not in the expected format (5 digits)."
    r = check_tax_id("99999", bad_prefix=lambda v: v[:2], **kw)  # type: ignore[arg-type]
    assert r.code is ValidationCode.TAX_ID_PREFIX
    assert r.message == "This Test id starts with 99, which is not issued."


@pytest.mark.parametrize(
    ("status", "ok", "warned"),
    [(ChecksumStatus.VERIFIED, False, False), (ChecksumStatus.UNOFFICIAL, True, True)],
)
def test_checksum_severity_follows_status(status: ChecksumStatus, ok: bool, warned: bool) -> None:
    r = check_tax_id(
        "12341",
        name="Test id",
        hint="",
        pattern=FIVE,
        checksum=_sum_is_even,
        checksum_status=status,
    )
    assert r.ok is ok
    assert bool(r.warnings) is warned
    assert ValidationCode.TAX_ID_CHECKSUM in r.codes
    assert r.value == "12341"


def test_normalize_tax_id_handles_arabic_indic_digits() -> None:
    assert normalize_tax_id("١٢٣-٤٥٦-٧٨٩") == "123456789"
    assert normalize_tax_id("۱۲۳ ۴۵۶") == "123456"
    assert normalize_tax_id(" ab.c/d-e ") == "ABCDE"


ANY = re.compile(".*")


def _clean(raw: str) -> Result[str]:
    return check_tax_id(raw, name="x", hint="", pattern=ANY)


def _warned(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="x",
        hint="",
        pattern=ANY,
        checksum=lambda v: False,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def _format_error(raw: str) -> Result[str]:
    return check_tax_id(raw, name="x", hint="", pattern=re.compile("nomatch"))


def _checksum_error(raw: str) -> Result[str]:
    return check_tax_id(raw, name="x", hint="", pattern=ANY, checksum=lambda v: False)


def test_first_valid_prefers_clean_pass_then_warning_then_deep_error() -> None:
    assert not first_valid("A", _warned, _clean).warnings
    assert first_valid("A", _format_error, _warned).warnings
    assert first_valid("A", _format_error, _checksum_error).code is ValidationCode.TAX_ID_CHECKSUM
    assert first_valid("A", _format_error, _format_error).code is ValidationCode.TAX_ID_FORMAT


def test_fiscal_month_bounds() -> None:
    base = get_pack("_global")
    for bad in (0, 13):
        with pytest.raises(ValueError, match="fiscal_year_start_month"):
            dataclasses.replace(base, fiscal_year_start_month=bad)


def test_unknown_tax_id_type() -> None:
    r = get_pack("IN").validate_tax_id("ein", "123")
    assert r.code is ValidationCode.TAX_ID_TYPE_UNKNOWN
    assert r.message == "EIN is not a tax id used in India."


def test_tax_id_lookup_is_case_insensitive() -> None:
    t = get_pack("IN").tax_id_type(" gstin ")
    assert isinstance(t, TaxIdType)
    assert t.code == "GSTIN"


def test_tariff_by_direction() -> None:
    sched = TariffSchedule(name="Imp", import_digits=(10,), export_name="Exp", export_digits=(8,))
    pack = CountryPack(
        code="ZZ", name="Test", default_currency="USD", fiscal_year_start_month=1, tariff=sched
    )
    assert pack.validate_tariff_code("8471.30.00.00").ok
    exp = pack.validate_tariff_code("8471.30.00.00", TradeDirection.EXPORT)
    assert exp.code is ValidationCode.HS_LENGTH
    assert "Exp codes have 8 digits" in (exp.message or "")
    assert pack.validate_tariff_code("8471.30.00", TradeDirection.EXPORT).ok
    same = TariffSchedule(name="One", import_digits=(8,))
    assert same.digits_for(TradeDirection.EXPORT) == (8,)
    assert same.name_for(TradeDirection.EXPORT) == "One"


def test_country_property() -> None:
    assert get_pack("IN").country == "IN"
    assert get_pack("DE").country == "DE"
    assert get_pack("EU").country is None
    assert get_pack(None).country is None
