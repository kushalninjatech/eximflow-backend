"""Viet Nam pack, identity and records (#189): MST shapes, VNACCS registration, retention,
residency, e-invoice numbering and the 2026-2027 calendar. Synthetic numbers only."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, StartEvent, Weekday
from app.packs.registry import get_pack
from app.packs.vn.pack import validate_mst
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from tests.packs import synth

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"
PACK = get_pack("VN")


def test_ac1_mst() -> None:
    mst = synth.mst(random.Random(7))
    ok = validate_mst(mst)
    assert (ok.ok, ok.value, ok.warnings) == (True, mst, ())
    # Dependent unit: 10 + 3, written with a hyphen, stored as 13 digits.
    dep = validate_mst(f"{mst}-001")
    assert (dep.ok, dep.value, dep.warnings) == (True, f"{mst}001", ())
    assert validate_mst(f"{mst}001").value == f"{mst}001"
    # Individuals and household businesses: the 12-digit personal ID (from 1 Jul 2025).
    assert validate_mst("012345678901").value == "012345678901"
    for bad in ("123", "123456789", "01234567890", "0123456789-000", "ABCDEFGHIJ", ""):
        r = validate_mst(bad)
        assert not r.ok, bad
    assert validate_mst("123").code in (ValidationCode.TAX_ID_FORMAT,)
    assert PACK.validate_tax_id("MST", f"{mst}-001").value == f"{mst}001"


def test_ac1_mst_check_digit_is_unofficial_so_it_warns() -> None:
    mst = synth.mst(random.Random(8))
    bumped = mst[:9] + str((int(mst[9]) + 1) % 10)
    for raw in (bumped, f"{bumped}-002"):
        r = validate_mst(raw)
        assert r.ok  # never blocks
        assert [w.code for w in r.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    mst_type = PACK.tax_id_type("MST")
    assert mst_type is not None
    assert mst_type.checksum is ChecksumStatus.UNOFFICIAL


def test_ac2_vnaccs() -> None:
    regs = {r.code: r for r in PACK.registration_types()}
    vnaccs = regs["VNACCS_REGISTRATION"]
    assert vnaccs.validate("  TERM-0001 ").value == "TERM-0001"
    assert not vnaccs.validate("   ").ok
    sig = regs["DIGITAL_SIGNATURE"]
    assert sig.expires
    assert sig.validate("5400AB12").ok


def test_ac3_records_calendar() -> None:
    by_code = {r.code: r for r in PACK.retention}
    ten = by_code["ACCOUNTING_DOCUMENTS"]
    five = by_code["OTHER_ACCOUNTING_DOCUMENTS"]
    assert (ten.years, five.years) == (10, 5)
    # Counted from the close of the accounting period, never earlier.
    assert ten.start is five.start is StartEvent.END_OF_FISCAL_YEAR
    assert ten.provenance.status is FactStatus.TO_VERIFY
    assert by_code["CUSTOMS_DOSSIER"].years == 5

    residency = PACK.residency
    assert residency is not None
    assert residency.suggested_cells == ("ap-1",)
    assert "PERSONAL_DATA_TRANSFERS" in {r.code for r in residency.rules}

    numbering = {n.document: n for n in PACK.numbering}["CI"]
    assert numbering.allows("1")
    assert numbering.allows("00000001")
    assert not numbering.allows("123456789")
    assert not numbering.allows("A1")
    assert numbering.provenance.status is FactStatus.TO_VERIFY

    cal = PACK.calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert set(cal.weekend) == {Weekday.SAT, Weekday.SUN}
    assert cal.provenance.status is FactStatus.TO_VERIFY
    assert any("chinhphu.vn" in s for s in cal.provenance.sources)

    vn26, vn27 = calendar_for("VN", date(2026, 6, 1)), calendar_for("VN", date(2027, 6, 1))
    assert vn26.calendar_known
    assert vn26.holidays_known
    required = [
        date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19), date(2026, 4, 27),
        date(2026, 9, 2), date(2026, 11, 24),
        date(2027, 2, 5), date(2027, 2, 8), date(2027, 2, 9), date(2027, 2, 10),
        date(2027, 9, 2), date(2027, 9, 3), date(2027, 11, 24),
    ]  # fmt: skip
    for day in required:
        cal_of = vn26 if day.year == 2026 else vn27
        assert not cal_of.is_business_day(day), day
    assert vn27.is_business_day(date(2027, 2, 11))  # first working day after the Tet break


def test_all_new_data_is_registered_to_verify() -> None:
    text = REGISTER.read_text(encoding="utf-8")
    for item in ("VN-VNACCS-REGISTRATION", "VN-INVOICE-NUMBERING", "VN-CALENDAR",
                 "VN-MST-FORMAT", "VN-MST-CHECK-DIGIT", "VN-ACCOUNTING-RECORD-RETENTION"):  # fmt: skip
        assert f"id: {item}" in text
    assert not any(
        f.provenance.status is FactStatus.VERIFIED for f in (*PACK.numbering, *PACK.calendar)
    )


@pytest.mark.parametrize("raw", ["0101234567-001", "0101234567001"])
def test_ac1_synthetic_dependent_unit_normalises(raw: str) -> None:
    r = validate_mst(raw)
    assert r.ok
    assert r.value == "0101234567001"
