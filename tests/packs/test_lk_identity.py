"""Sri Lanka pack, identity and records (#307): the TIN, the VAT and Customs registrations,
retention, residency and the 2026-2027 calendar with every Poya day. Synthetic numbers only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import holidays
import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.lk import PACK
from app.packs.lk.facts import POYA_DAYS, PUBLIC_HOLIDAYS
from app.packs.lk.identity import validate_tin, validate_vat_registration
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

# Gazette Extraordinary 2493/05 (16 June 2026), "Full Moon Poya Day" rows, read 2026-12-11.
GAZETTE_POYA_2027 = {
    date(2027, 1, 22), date(2027, 2, 20), date(2027, 3, 22), date(2027, 4, 20),
    date(2027, 5, 19), date(2027, 6, 18), date(2027, 7, 18), date(2027, 8, 16),
    date(2027, 9, 15), date(2027, 10, 15), date(2027, 11, 13), date(2027, 12, 13),
}  # fmt: skip
# Gazette Extraordinary 2438/22 (27 May 2025), "Full Moon Poya Day" rows (Adhi Poson included).
GAZETTE_POYA_2026 = {
    date(2026, 1, 3), date(2026, 2, 1), date(2026, 3, 2), date(2026, 4, 1),
    date(2026, 5, 1), date(2026, 5, 30), date(2026, 6, 29), date(2026, 7, 29),
    date(2026, 8, 27), date(2026, 9, 26), date(2026, 10, 25), date(2026, 11, 24),
    date(2026, 12, 23),
}  # fmt: skip


# ---------------------------------------------------------------------------------------------
# AC1: TIN


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("123456789", "123456789"),
        ("123-456-789", "123456789"),
        (" 123 456 789 ", "123456789"),
        ("000000001", "000000001"),
        ("987654321", "987654321"),
    ],
)
def test_ac1_tin(raw: str, value: str) -> None:
    ok = validate_tin(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())
    assert get_pack("LK").validate_tax_id("TIN", raw).value == value


@pytest.mark.parametrize(
    "raw", ["12345678", "1234567890", "12345678A", "ABCDEFGHI", "1234567 89 0"]
)
def test_ac1_tin_bad_shapes(raw: str) -> None:
    bad = validate_tin(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT), raw
    assert bad.errors[0].params["hint"] == "9 digits"


def test_ac1_tin_type() -> None:
    blank = validate_tin("  ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    tin = PACK.tax_id_type("tin")
    assert tin is not None
    assert (tin.hint, tin.checksum) == ("9 digits", ChecksumStatus.NONE)
    assert tin.on_trade_documents


# ---------------------------------------------------------------------------------------------
# AC2: VAT and Customs registrations


def test_ac2_registrations() -> None:
    pack = get_pack("LK")
    types = {r.code: r for r in pack.registrations}
    assert {
        "VAT_REGISTRATION",
        "CUSTOMS_E_REGISTRATION",
        "ASYCUDA_USER",
        "WEB_VAT_DATABASE",
    } <= set(types)
    assert types["VAT_REGISTRATION"].on_trade_documents
    assert types["VAT_REGISTRATION"].validator is not None
    for code in ("CUSTOMS_E_REGISTRATION", "ASYCUDA_USER", "WEB_VAT_DATABASE"):
        assert types[code].validator is None  # free text: no published shape
        assert pack.validate_registration(code, "SYN-0001").ok
    assert pack.registration_type("TIN") is not None  # the tax id is a registration too


def test_ac2_vat_registration_shape() -> None:
    assert validate_vat_registration("123456789 7000").value == "1234567897000"
    assert validate_vat_registration("1234567892525").ok
    assert PACK.validate_registration("vat_registration", "1234567897000").ok
    for raw in ("123456789", "12345678970000", "123456789700A", "TIN123456789"):
        bad = validate_vat_registration(raw)
        assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT), raw
    blank = validate_vat_registration("")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    assert not PACK.validate_registration("CUSTOMS_E_REGISTRATION", "  ").ok


# ---------------------------------------------------------------------------------------------
# AC3: retention, residency, calendar with every Poya day


def test_ac3_retention_and_residency() -> None:
    pack = get_pack("LK")
    (records,) = [r for r in pack.retention if r.code == "BUSINESS_RECORDS"]
    assert records.years == 5
    assert records.start is StartEvent.ISSUE
    assert "s.120" in records.legal_basis
    assert {"CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"} <= set(records.document_types)
    (vat,) = [r for r in pack.retention if r.code == "VAT_TAX_INVOICE"]
    assert (vat.years, vat.start) == (5, StartEvent.END_OF_TAX_YEAR)
    assert vat.document_types == ("CI",)
    assert "s.20(4)" in vat.legal_basis
    assert vat.status is FactStatus.TO_VERIFY
    assert records.status is FactStatus.TO_VERIFY

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pdpa,) = [r for r in pack.residency.rules if r.code == "PDPA_TRANSFERS"]
    assert not pdpa.records_in_country
    assert "s.26" in pdpa.legal_basis
    assert "No. 22 of 2025" in pdpa.legal_basis


def test_ac3_calendar_declares_poya_days() -> None:
    cal = get_pack("LK").calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "LK")
    assert len(cal.provenance.sources) == 2
    assert any("Poya" in n for n in cal.notes)


def test_ac3_poya_days_match_the_gazettes() -> None:
    assert set(POYA_DAYS[2026]) == GAZETTE_POYA_2026
    assert set(POYA_DAYS[2027]) == GAZETTE_POYA_2027
    assert len(POYA_DAYS[2026]) == 13
    assert len(POYA_DAYS[2027]) == 12
    for year, days in POYA_DAYS.items():
        assert set(days) <= set(PUBLIC_HOLIDAYS[year])
        assert len(set(PUBLIC_HOLIDAYS[year])) == len(PUBLIC_HOLIDAYS[year])
    assert len(PUBLIC_HOLIDAYS[2026]) == 25
    assert len(PUBLIC_HOLIDAYS[2027]) == 25


def test_ac3_business_days_skip_2026_holidays() -> None:
    """The holidays package knows every 2026 gazette holiday; the core calendar reads it."""
    package = set(holidays.country_holidays("LK", years=2026))
    assert set(PUBLIC_HOLIDAYS[2026]) <= package
    lk = calendar_for("LK", date(2026, 6, 1))
    assert lk.holidays_known
    assert lk.weekend == frozenset({5, 6})
    for poya in POYA_DAYS[2026]:
        assert not lk.is_business_day(poya), poya
    assert not lk.is_business_day(date(2026, 4, 14))
    assert lk.is_business_day(date(2026, 6, 30))


# ---------------------------------------------------------------------------------------------
# AC4: provenance for every datum, and the register


def test_ac4_every_fact_has_provenance() -> None:
    pack = get_pack("LK")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:BUSINESS_RECORDS",
        "retention:VAT_TAX_INVOICE",
        "calendar",
        "residency:PDPA_TRANSFERS",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("http") for s in fact.provenance.sources), key
    assert PACK.tax_ids[0].checksum is not ChecksumStatus.VERIFIED
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:LK:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "LK-TIN-SHAPE",
        "LK-VAT-REGISTRATION",
        "LK-CUSTOMS-REGISTRATIONS",
        "LK-BUSINESS-RECORDS",
        "LK-CUSTOMS-RECORDS",
        "LK-PDPA-TRANSFERS",
        "LK-CALENDAR",
    } <= ids
