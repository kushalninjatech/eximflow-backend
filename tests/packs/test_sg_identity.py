"""Singapore pack, identity and records (#160): UEN shapes, GST registration, Customs Account,
retention, PDPA residency and the 2026-2027 calendar. Synthetic numbers only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack
from app.packs.sg.identity import validate_gst_registration, validate_uen
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

GOOD_UENS = [
    "53499999X", "12345678A", "53499999V",  # business
    "201912345K", "201812121R", "198012345Z", "200000001A", "199912345B",  # local company
    "T09LL0001B", "T18LL7777F", "T20VC0001A", "S95PF0012C", "R12LP3456D",  # other
]  # fmt: skip
BAD_UENS = [
    "2019123456",  # no letter
    "5349999X",  # business too short
    "534999999X",  # business too long
    "53499999",  # no letter
    "1A991234X",  # letter in the digits
    "189912345K",  # year 1899
    "299912345K",  # year 2999
    "201912345",  # no check letter
    "T09LL001B",  # too few digits
    "T0ALL0001B",  # non-digit year
    "T09L10001B",  # digit in entity type
    "X09LL0001B",  # wrong prefix
    "T09LL0001",  # no letter
    "",  # blank
]


@pytest.mark.parametrize("raw", GOOD_UENS)
def test_ac1_uen_shapes(raw: str) -> None:
    ok = validate_uen(raw)
    assert (ok.ok, ok.value, ok.warnings) == (True, raw, ())
    assert validate_uen(f" {raw[:4]}-{raw[4:]} ").value == raw
    assert get_pack("SG").validate_tax_id("UEN", raw).ok
    uen = get_pack("SG").tax_id_type("uen")
    assert uen is not None
    assert uen.checksum is ChecksumStatus.NONE


@pytest.mark.parametrize("raw", BAD_UENS)
def test_ac1_uen_bad_shapes(raw: str) -> None:
    bad = validate_uen(raw)
    assert not bad.ok
    assert bad.code in (ValidationCode.TAX_ID_FORMAT, ValidationCode.REQUIRED)


def test_ac1_counts() -> None:
    assert len(GOOD_UENS) >= 5
    assert len(BAD_UENS) >= 5


def test_ac2_registrations() -> None:
    pack = get_pack("SG")
    types = {r.code: r for r in pack.registrations}
    assert {"GST_REGISTRATION", "CUSTOMS_ACCOUNT"} <= set(types)
    assert types["CUSTOMS_ACCOUNT"].validator is None  # no published number shape
    assert pack.validate_registration("gst_registration", "201912345K").ok
    for other in ("M20123456K", "MR1234567X", "M2-0123456-K"):  # not UENs: free text, a warning
        free = pack.validate_registration("gst_registration", other)
        assert free.ok, other
        assert free.warnings, other
    assert not validate_gst_registration("").ok
    assert not validate_gst_registration("X" * 65).ok
    assert pack.validate_registration("customs_account", "SYN-ACCT-1").ok
    assert pack.registration_type("UEN") is not None


def test_ac3_records_residency_calendar() -> None:
    pack = get_pack("SG")
    rules = {r.code: r for r in pack.retention}
    assert {"CUSTOMS_DOCUMENTS", "GST_RECORDS", "INCOME_TAX_RECORDS"} <= set(rules)
    for code in ("CUSTOMS_DOCUMENTS", "GST_RECORDS"):
        assert rules[code].years == 5
    # counted from the event the law names or later, never from issue
    assert rules["CUSTOMS_DOCUMENTS"].start is StartEvent.TRANSACTION_END
    assert rules["GST_RECORDS"].start is StartEvent.END_OF_FISCAL_YEAR
    assert "s.46" in rules["GST_RECORDS"].legal_basis
    assert "s.67" in rules["INCOME_TAX_RECORDS"].legal_basis
    assert rules["INCOME_TAX_RECORDS"].years == 6  # 5 years from the YA, the year after the period

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pdpa,) = [r for r in pack.residency.rules if r.code == "PDPA_TRANSFER_LIMITATION"]
    assert not pdpa.records_in_country
    assert "s.26" in pdpa.legal_basis

    cal = pack.calendar_on(date(2026, 12, 10))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "SG")
    required = {
        2026: [(1, 1), (2, 17), (2, 18), (3, 21), (4, 3), (5, 1), (5, 27), (6, 1), (8, 10),
               (11, 9), (12, 25)],
        2027: [(1, 1), (2, 6), (2, 8), (3, 10), (3, 26), (5, 17), (5, 20), (8, 9), (10, 28)],
    }  # fmt: skip
    for year, days in required.items():
        sg = calendar_for("SG", date(year, 6, 1))
        assert sg.calendar_known
        assert sg.holidays_known
        assert sg.weekend == frozenset({5, 6})
        for month, day in days:
            d = date(year, month, day)
            if d.weekday() < 5:
                assert not sg.is_business_day(d), d  # substitute Mondays included


def test_ac4_provenance() -> None:
    pack = get_pack("SG")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:CUSTOMS_DOCUMENTS",
        "retention:GST_RECORDS",
        "retention:INCOME_TAX_RECORDS",
        "calendar",
        "residency:PDPA_TRANSFER_LIMITATION",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:SG:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "SG-UEN-SHAPES",
        "SG-GST-REGISTRATION",
        "SG-CUSTOMS-ACCOUNT",
        "SG-CUSTOMS-RECORDS",
        "SG-INVOICE-NUMBERING",
    } <= ids
