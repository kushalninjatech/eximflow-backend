"""South Korea pack, identity and records (#135): BRN, corporate registration number, customs
clearance code, retention, residency and calendar. Synthetic numbers only."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import pytest

from app.core.constants import TradeDirection
from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.kr import PACK
from app.packs.kr.identity import (
    brn_check_digit,
    validate_brn,
    validate_corporate_registration_number,
)
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs import synth
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"


def test_ac1_brn() -> None:
    rng = random.Random("kr-brn")
    for _ in range(8):
        raw = synth.kr_brn(rng)
        dashed = f"{raw[:3]}-{raw[3:5]}-{raw[5:]}"
        for form in (raw, dashed):
            ok = validate_brn(form)
            assert (ok.ok, ok.value, ok.warnings) == (True, raw, ()), form
        assert PACK.validate_tax_id("BRN", dashed).value == raw
    assert brn_check_digit("123456789") == 1


@pytest.mark.parametrize("raw", ["", "12345", "123456789012", "123-45-6789A", "ABCDEFGHIJ"])
def test_ac1_brn_bad_shapes(raw: str) -> None:
    bad = validate_brn(raw)
    assert not bad.ok
    assert bad.code in {ValidationCode.TAX_ID_FORMAT, ValidationCode.REQUIRED}


def test_ac1_brn_wrong_check_digit_warns_never_blocks() -> None:
    rng = random.Random("kr-brn-bad")
    for _ in range(6):
        raw = synth.kr_brn(rng)
        wrong = raw[:9] + str((int(raw[9]) + 1) % 10)
        bad = validate_brn(wrong)
        assert bad.ok
        assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    brn = PACK.tax_id_type("BRN")
    assert brn is not None
    assert brn.checksum is ChecksumStatus.UNOFFICIAL


def test_ac2_corp_and_customs_codes() -> None:
    rng = random.Random("kr-crn")
    for _ in range(6):
        raw = synth.kr_crn(rng)
        for form in (raw, f"{raw[:6]}-{raw[6:]}"):
            ok = validate_corporate_registration_number(form)
            assert (ok.ok, ok.value, ok.warnings) == (True, raw, ()), form
        wrong = raw[:12] + str((int(raw[12]) + 1) % 10)
        warned = validate_corporate_registration_number(wrong)
        assert warned.ok
        assert [w.code for w in warned.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    for raw in ("12345", "12345678901234"):  # length not cited officially: warns, never blocks
        odd = validate_corporate_registration_number(raw)
        assert odd.ok, raw
        assert [w.code for w in odd.warnings] == [ValidationCode.TAX_ID_FORMAT], raw
    bad = validate_corporate_registration_number("12345678901A2")
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    crn = PACK.tax_id_type("CORPORATE_REGISTRATION_NUMBER")
    assert crn is not None
    assert crn.checksum is ChecksumStatus.UNOFFICIAL
    # No format was read for the customs clearance code: free text, no validator.
    code = PACK.registration_type("CUSTOMS_CLEARANCE_CODE")
    assert code is not None
    assert code.validator is None
    assert PACK.validate_registration("CUSTOMS_CLEARANCE_CODE", "ABC1-23-4-56789").ok
    assert not PACK.validate_registration("CUSTOMS_CLEARANCE_CODE", "  ").ok


def test_ac3_retention() -> None:
    by = {r.code: r for r in get_pack("KR").retention}
    tax, offshore = by["TAX_RECORDS"], by["OFFSHORE_TAX_RECORDS"]
    assert (tax.years, tax.start) == (5, StartEvent.FILING_DEADLINE)
    assert (offshore.years, offshore.start) == (7, StartEvent.FILING_DEADLINE)
    imp, exp = by["IMPORT_CUSTOMS_DOCUMENTS"], by["EXPORT_CUSTOMS_DOCUMENTS"]
    assert (imp.years, imp.direction) == (5, TradeDirection.IMPORT)
    assert (exp.years, exp.direction) == (3, TradeDirection.EXPORT)
    assert imp.document_types == exp.document_types == ("CUSTOMS_DEC",)
    bonded = by["BONDED_CUSTOMS_RECORDS"]
    assert (bonded.years, bonded.start) == (2, StartEvent.DECLARATION_ACCEPTANCE)
    for rule in (imp, exp, bonded):
        assert any("joNo=000300" in s or "joNo=001200" in s for s in rule.provenance.sources)
    assert "85-3" in tax.legal_basis


OFFICIAL_2026 = {
    date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18),
    date(2026, 3, 2), date(2026, 5, 1), date(2026, 5, 5), date(2026, 5, 25), date(2026, 6, 3),
    date(2026, 8, 17), date(2026, 9, 24), date(2026, 9, 25), date(2026, 10, 5),
    date(2026, 10, 9), date(2026, 12, 25),
}  # fmt: skip
OFFICIAL_2027 = {
    date(2027, 1, 1), date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 1),
    date(2027, 5, 3), date(2027, 5, 5), date(2027, 5, 13), date(2027, 8, 16),
    date(2027, 9, 14), date(2027, 9, 15), date(2027, 9, 16), date(2027, 10, 4),
    date(2027, 10, 11), date(2027, 12, 27),
}  # fmt: skip


def test_ac4_residency_calendar() -> None:
    pack = get_pack("KR")
    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pipa,) = [r for r in pack.residency.rules if r.code == "PIPA_TRANSFERS"]
    assert pipa.authorisation is None
    assert not pipa.records_in_country
    assert pipa.provenance.sources
    cal = pack.calendar_on(date(2026, 12, 10))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "KR")
    assert cal.provenance.sources
    assert any("ad hoc" in n and "#970/#978" in n for n in cal.notes)


@pytest.mark.parametrize(("year", "required"), [(2026, OFFICIAL_2026), (2027, OFFICIAL_2027)])
def test_ac4_calendar_includes_required_dates(year: int, required: set[date]) -> None:
    kr = calendar_for("KR", date(year, 6, 1))
    assert kr.calendar_known
    assert kr.holidays_known
    assert kr.weekend == frozenset({5, 6})
    assert [d for d in sorted(required) if kr.is_business_day(d)] == []


def test_ac5_provenance() -> None:
    pack = get_pack("KR")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    new = {"retention:BONDED_CUSTOMS_RECORDS", "calendar"}
    assert new <= set(keys)
    for key in new:
        assert keys[key].status is FactStatus.TO_VERIFY, key
        assert all(s.startswith("https://") for s in keys[key].provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:KR:{k}" for k in new} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "KR-BRN-CHECK-DIGIT",
        "KR-CORPORATE-REGISTRATION-NUMBER",
        "KR-CUSTOMS-CLEARANCE-CODE",
        "KR-BONDED-RECORDS",
        "KR-CALENDAR",
        "KR-INVOICE-NUMBERING",
    } <= ids
