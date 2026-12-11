"""Thailand pack, identity and records (#174): TIN, registrations, retention, residency,
numbering and the 2026-2027 calendar. Synthetic numbers only."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import holidays

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack
from app.packs.th.pack import tin_check_digit, validate_tin
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs import synth
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"


def test_ac1_tin() -> None:
    rng = random.Random(174)
    valid = [synth.th_tin(rng) for _ in range(6)] + ["0105556012341"]
    for value in valid:
        r = validate_tin(value)
        assert r.ok, value
        assert not r.warnings, value
        assert tin_check_digit(value[:12]) == int(value[12])
    assert validate_tin(" 0-1055-56012-34-1 ").value == "0105556012341"
    # wrong check digit: a warning, never a block (the algorithm is not published)
    for value in valid:
        bad = value[:12] + str((int(value[12]) + 1) % 10)
        r = validate_tin(bad)
        assert r.ok, bad
        assert r.warnings[0].code is ValidationCode.TAX_ID_CHECKSUM
    for raw in ("", "010555601234", "01055560123412", "9105556012341", "010555601234A"):
        assert not validate_tin(raw).ok, raw
    tin = get_pack("TH").tax_id_type("TIN")
    assert tin is not None
    assert tin.checksum is ChecksumStatus.UNOFFICIAL


def test_ac2_registrations() -> None:
    pack = get_pack("TH")
    codes = {r.code for r in pack.registrations}
    assert {"VAT_REGISTRATION", "E_CUSTOMS_REGISTRATION"} <= codes
    for code in ("VAT_REGISTRATION", "E_CUSTOMS_REGISTRATION"):
        reg = pack.registration_type(code)
        assert reg is not None
        assert reg.validate("SYN-0001").ok
        assert not reg.validate("  ").ok
    assert pack.registration_type("TIN") is not None


def test_ac3_records_calendar() -> None:
    pack = get_pack("TH")
    (tax,) = [r for r in pack.retention if r.code == "TAX_RECORDS"]
    assert (tax.years, tax.start) == (5, StartEvent.FILING_DEADLINE)
    assert "s.87/3" in tax.legal_basis
    assert "CI" in tax.document_types

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pdpa,) = [r for r in pack.residency.rules if r.code == "PDPA_TRANSFERS"]
    assert not pdpa.records_in_country
    assert pdpa.authorisation is None

    # s.86/4 asks only for a serial number: no format to model (register TH-INVOICE-NUMBERING)
    assert pack.numbering == ()

    cal = pack.calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "TH")
    assert "2026-12-16" in " ".join(cal.notes) or "16 December 2026" in " ".join(cal.notes)

    required = {
        2026: [
            date(2026, 1, 1), date(2026, 4, 6), date(2026, 4, 13), date(2026, 4, 14),
            date(2026, 4, 15), date(2026, 5, 1), date(2026, 7, 28), date(2026, 8, 12),
            date(2026, 10, 13), date(2026, 10, 23), date(2026, 12, 10), date(2026, 12, 31),
        ],
        2027: [
            date(2027, 1, 1), date(2027, 4, 6), date(2027, 4, 13), date(2027, 4, 14),
            date(2027, 4, 15), date(2027, 7, 28), date(2027, 8, 12), date(2027, 10, 13),
            date(2027, 12, 10), date(2027, 12, 31),
        ],
    }  # fmt: skip
    for year, dates in required.items():
        package = holidays.country_holidays("TH", years=year)
        assert set(dates) <= set(package)
        th = calendar_for("TH", date(year, 6, 1))
        assert th.calendar_known
        assert th.holidays_known
        assert th.weekend == frozenset({5, 6})
        for d in dates:
            assert not th.is_business_day(d), d


def test_ac4_provenance_and_register() -> None:
    pack = get_pack("TH")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:TAX_RECORDS",
        "calendar",
        "residency:PDPA_TRANSFERS",
    }
    assert expected <= set(keys)
    for key in expected:
        assert keys[key].status is FactStatus.TO_VERIFY, key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:TH:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "TH-TIN-CHECK-DIGIT",
        "TH-VAT-REGISTRATION",
        "TH-E-CUSTOMS-REGISTRATION",
        "TH-TAX-RECORDS",
        "TH-ACCOUNTING-ACT-RETENTION",
        "TH-PDPA-TRANSFERS",
        "TH-CALENDAR",
        "TH-INVOICE-NUMBERING",
    } <= ids
