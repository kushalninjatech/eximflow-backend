"""Philippines pack, identity and records (#243): the BIR TIN with a 3- or 5-digit branch code,
BOC / SEC / DTI registrations, books-and-records retention, DPA residency, invoice numbering and
the 2026-2027 calendar. Synthetic numbers only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import holidays
import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.ph import PACK
from app.packs.ph.identity import validate_tin
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("123-456-789-000", "123456789000"),  # 3-digit branch, head office
        ("123 456 789 001", "123456789001"),
        ("123456789012", "123456789012"),
        ("987-654-321-00000", "98765432100000"),  # 5-digit branch
        ("123-456-789-00005", "12345678900005"),
        (" 555.000.111.00000 ", "55500011100000"),
    ],
)
def test_ac1_tin_branch(raw: str, value: str) -> None:
    ok = validate_tin(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, value, ())
    assert get_pack("PH").validate_tax_id("tin", raw).value == value


@pytest.mark.parametrize(
    "raw",
    [
        "123456789",  # no branch code
        "123-456-789-0",  # 1-digit branch
        "123-456-789-0000",  # 4-digit branch
        "123-456-789-000000",  # 6-digit branch
        "12345678-000",  # 8-digit base
        "123-456-78A-000",  # a letter
        "ABCDEFGHIJKL",
    ],
)
def test_ac1_tin_invalid(raw: str) -> None:
    bad = validate_tin(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)


def test_ac1_tin_empty_and_type() -> None:
    assert validate_tin("").code is ValidationCode.REQUIRED
    tin = PACK.tax_id_type("TIN")
    assert tin is not None
    assert tin.checksum is ChecksumStatus.NONE  # BIR publishes no check digit
    assert PACK.registration_type("TIN") is not None


def test_ac2_registrations() -> None:
    types = {r.code: r for r in PACK.registrations}
    assert {"BOC_ACCREDITATION", "SEC_REGISTRATION", "DTI_REGISTRATION"} <= set(types)
    assert types["BOC_ACCREDITATION"].expires
    assert types["DTI_REGISTRATION"].expires
    assert not types["SEC_REGISTRATION"].expires
    for code in ("BOC_ACCREDITATION", "SEC_REGISTRATION", "DTI_REGISTRATION"):
        assert PACK.validate_registration(code, " CS2020-12345 ").ok
        assert not PACK.validate_registration(code, " ").ok


def test_ac3_records_calendar() -> None:
    pack = get_pack("PH")
    assert problems(pack) == []
    (books,) = [r for r in pack.retention if r.code == "BOOKS_AND_RECORDS"]
    assert (books.years, books.start) == (10, StartEvent.FILING_DEADLINE)  # never earlier
    assert "RR 5-2014" in books.legal_basis
    assert "s. 235" in books.legal_basis
    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (dpa,) = [r for r in pack.residency.rules if r.code == "DPA_2012"]
    assert not dpa.records_in_country
    assert "RA 10173" in dpa.legal_basis
    (numbering,) = [n for n in pack.numbering if n.document == "CI"]
    assert numbering.allows("0000123")
    assert not numbering.allows("")
    for year, dates in {
        2026: {date(2026, 1, 1), date(2026, 4, 2), date(2026, 4, 3), date(2026, 4, 9),
               date(2026, 5, 1), date(2026, 6, 12), date(2026, 8, 31), date(2026, 11, 30),
               date(2026, 12, 25), date(2026, 12, 30), date(2026, 8, 21), date(2026, 12, 8)},
        2027: {date(2027, 1, 1), date(2027, 3, 25), date(2027, 3, 26), date(2027, 4, 9),
               date(2027, 6, 12), date(2027, 8, 30), date(2027, 11, 30), date(2027, 12, 25),
               date(2027, 12, 30), date(2027, 12, 8), date(2027, 2, 6),
               date(2027, 3, 27), date(2027, 11, 2), date(2027, 12, 24)},
    }.items():  # fmt: skip
        cal = pack.calendar_on(date(year, 6, 1))
        assert cal is not None
        assert cal.weekend == (Weekday.SAT, Weekday.SUN)
        assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "PH")
        assert dates <= set(holidays.country_holidays("PH", years=year))
        ph = calendar_for("PH", date(year, 6, 1))
        assert ph.holidays_known
        assert not any(ph.is_business_day(d) for d in dates if d.weekday() < 5)
    keys = dict(pack.keyed_facts())
    expected = {"retention:BOOKS_AND_RECORDS", "residency:DPA_2012", "numbering:CI", "calendar"}
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:PH:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items if item.country == "PH"}
    assert {"PH-TIN", "PH-BOC-ACCREDITATION", "PH-SEC-REGISTRATION", "PH-DTI-REGISTRATION"} <= ids
