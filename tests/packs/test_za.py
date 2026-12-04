"""South Africa pack, identity and records (#159): the SARS customs client number, the business
calendar, the fiscal year, record retention and POPIA residency. Synthetic numbers only."""

from __future__ import annotations

import random
import string
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import OTHER_REGISTRATION, TRADE_RECORD_TYPES
from app.packs.coverage import Depth, TierRow
from app.packs.facts import (
    KNOWN_CELLS,
    FactStatus,
    HolidaySource,
    PackFact,
    StartEvent,
    Weekday,
)
from app.packs.registry import PACKS, get_pack, record_retention
from app.packs.za import PACK
from app.packs.za.registrations import CUSTOMS_CLIENT, GENERAL_CLIENT_NUMBER
from app.packs.za.registrations import SOURCES as REGISTRATION_SOURCES
from app.services.calendars.business_days import calendar_for
from app.services.country_pack_service import tier_of
from app.validators.codes import ValidationCode
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

ACCESSED = "2026-12-04"
NEW_RETENTION = ("TAX_RECORDS", "CUSTOMS_IMPORT_RECORDS", "CUSTOMS_EXPORT_RECORDS")
NEW_RESIDENCY = ("RECORDS_IN_REPUBLIC", "POPIA_TRANSFERS")


def _client_number(rng: random.Random) -> str:
    while (n := "".join(rng.choices(string.digits, k=8))) == GENERAL_CLIENT_NUMBER:
        continue
    return n


def _cites_with_access_date(fact: PackFact) -> None:
    sources = fact.provenance.sources
    assert any(s.startswith("https://") for s in sources), sources
    assert any(ACCESSED in s for s in sources), sources
    assert fact.status is FactStatus.TO_VERIFY
    assert fact.provenance.verify is not None
    assert "South Africa" in fact.provenance.verify  # names the expert check


# ---------------------------------------------------------------------------------------------
# AC1: the SARS customs client number registration, with its sourced shape


def test_ac1_customs_client_registration() -> None:
    reg = PACK.registration_type("CUSTOMS_CLIENT")
    assert reg is CUSTOMS_CLIENT
    assert reg.name == "SARS customs client number (importer/exporter)"
    assert reg.on_trade_documents
    assert reg.validator is not None  # a sourced shape, not free text
    assert not reg.multiple  # one number covers the importer and exporter client types
    assert not reg.expires
    # Listed first, then the tax ids, then OTHER (ADR 0078).
    codes = [t.code for t in PACK.registration_types()]
    assert codes == ["CUSTOMS_CLIENT", "VAT", "INCOME_TAX", "OTHER"]
    assert PACK.registration_types()[-1] is OTHER_REGISTRATION
    assert get_pack("za").registration_type("customs_client") is reg

    rng = random.Random("ZA-CUSTOMS-CLIENT")
    for _ in range(50):
        raw = _client_number(rng)
        result = PACK.validate_registration("CUSTOMS_CLIENT", raw)
        assert result.ok, raw
        assert result.value == raw
    # Separators and surrounding spaces are normalised away.
    assert PACK.validate_registration("CUSTOMS_CLIENT", " 1234 5678 ").value == "12345678"
    assert PACK.validate_registration("CUSTOMS_CLIENT", "1234-5678").value == "12345678"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("   ", ValidationCode.REQUIRED),
        ("1234567", ValidationCode.TAX_ID_FORMAT),  # 7 digits
        ("123456789", ValidationCode.TAX_ID_FORMAT),  # 9 digits
        ("1234567A", ValidationCode.TAX_ID_FORMAT),  # N 8: digits only
        ("ABCDEFGH", ValidationCode.TAX_ID_FORMAT),
        (GENERAL_CLIENT_NUMBER, ValidationCode.TAX_ID_FORMAT),  # the general code isn't one
        ("7070 7070", ValidationCode.TAX_ID_FORMAT),
    ],
)
def test_ac1_customs_client_refuses_bad_numbers(raw: str, code: ValidationCode) -> None:
    result = PACK.validate_registration("CUSTOMS_CLIENT", raw)
    assert not result.ok
    assert result.code == code
    assert result.message


def test_ac1_general_code_message_explains() -> None:
    message = PACK.validate_registration("CUSTOMS_CLIENT", GENERAL_CLIENT_NUMBER).message
    assert message is not None
    assert "70707070" in message
    assert "agent" not in message.lower()


def test_ac1_registrations_row_is_deep() -> None:
    row = next(r for r in tier_of(PACK).rows if r.row is TierRow.REGISTRATIONS)
    assert row.depth is Depth.DEEP
    assert "CUSTOMS_CLIENT" in row.basis


def test_ac1_customs_client_sources_are_published() -> None:
    # The SARS pages behind the client number's shape reach the pack's published sources.
    for url in REGISTRATION_SOURCES:
        assert url.startswith("https://www.sars.gov.za/"), url
        assert url in PACK.sources
    assert len(set(PACK.sources)) == len(PACK.sources)


# ---------------------------------------------------------------------------------------------
# AC2: the ZA business calendar, to verify


def test_ac2_za_calendar() -> None:
    assert len(PACK.calendar) == 1
    cal = PACK.calendar[0]
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert cal.holiday_source is HolidaySource.PYTHON_HOLIDAYS
    assert (cal.holiday_country, cal.holiday_subdivision) == ("ZA", None)
    assert cal.member_state is None
    assert any("Sunday" in note and "Monday" in note for note in cal.notes)
    _cites_with_access_date(cal)
    assert "https://www.gov.za/about-sa/public-holidays" in cal.provenance.sources
    keys = [k for k, _ in PACK.keyed_facts()]
    assert "calendar" in keys


@pytest.mark.parametrize(
    ("day", "business"),
    [
        (date(2026, 12, 4), True),  # a Friday
        (date(2026, 12, 5), False),  # Saturday
        (date(2026, 12, 6), False),  # Sunday
        (date(2026, 12, 16), False),  # Day of Reconciliation
        (date(2026, 8, 10), False),  # Women's Day on a Sunday: the Monday is a holiday
        (date(2027, 3, 22), False),  # Human Rights Day on a Sunday, the Monday off
        (date(2026, 3, 23), True),  # Human Rights Day 2026 is a Saturday: no Monday off
    ],
)
def test_ac2_calendar_drives_business_days(day: date, business: bool) -> None:
    cal = calendar_for("ZA", day)
    assert cal.calendar_known
    assert cal.holidays_known
    assert cal.is_business_day(day) is business


# ---------------------------------------------------------------------------------------------
# Fiscal year


def test_fiscal_year_starts_in_march() -> None:
    # A company's financial year ends on the last day of February by default (IN 90 §4.1).
    assert PACK.fiscal_year_start_month == 3


# ---------------------------------------------------------------------------------------------
# AC3: retention rows with a legal basis, and the longest sourced period for workspace deletion


def test_ac3_new_retention_rows() -> None:
    by_code = {r.code: r for r in PACK.retention}
    # The existing row is unchanged and still first; the new rows follow it.
    assert [r.code for r in PACK.retention] == ["EXPORT_PROOF", *NEW_RETENTION]
    proof = by_code["EXPORT_PROOF"]
    assert (proof.years, proof.start) == (5, StartEvent.END_OF_CALENDAR_YEAR)

    tax = by_code["TAX_RECORDS"]
    assert (tax.years, tax.start, tax.direction) == (5, StartEvent.FILING_DEADLINE, None)
    assert "s.29" in tax.legal_basis
    assert "Tax Administration Act" in tax.legal_basis
    assert set(tax.document_types) == TRADE_RECORD_TYPES

    imports = by_code["CUSTOMS_IMPORT_RECORDS"]
    assert (imports.years, imports.start, imports.direction) == (
        5,
        StartEvent.IMPORT_ENTRY,
        TradeDirection.IMPORT,
    )
    exports = by_code["CUSTOMS_EXPORT_RECORDS"]
    assert (exports.years, exports.start, exports.direction) == (
        5,
        StartEvent.EXPORT,
        TradeDirection.EXPORT,
    )
    for row in (imports, exports):
        assert "Customs and Excise Act" in row.legal_basis
        assert "s.101" in row.legal_basis
        assert "CUSTOMS_DEC" in row.document_types
        assert set(row.document_types) <= KNOWN_DOCUMENT_TYPES
    for code in NEW_RETENTION:
        _cites_with_access_date(by_code[code])
        assert "start" in (by_code[code].provenance.verify or "")


def test_ac3_retention_longest() -> None:
    rule = record_retention("ZA")
    assert rule is PACK.record_retention  # the ZA rule, not the `_global` fallback
    assert rule is not PACKS["_global"].record_retention
    longest = max(r.years for r in PACK.retention)
    assert longest == 5
    # Counted from the issue date it covers the longest row's 5 years from the return's
    # submission: an ITR14 is due within 12 months after a financial year of up to 12 months.
    assert rule.years == 7
    assert rule.years >= longest
    assert "s.29(3)(a)" in rule.basis
    assert "s.101" in rule.basis
    # Deletion keeps every type a ZA retention row keeps: the trade records plus the customs
    # rows' packing lists and orders.
    assert rule.document_types >= TRADE_RECORD_TYPES
    assert rule.document_types == {t for r in PACK.retention for t in r.document_types}
    assert {"PL", "PO"} <= rule.document_types
    assert all(s.startswith("https://") for s in rule.sources)
    issued = date(2026, 3, 1)
    assert rule.retain_until("CI", issued) == date(2033, 3, 1)
    assert rule.retain_until("PL", issued) == date(2033, 3, 1)
    assert rule.retain_until("PO", issued) == date(2033, 3, 1)
    assert rule.retain_until("QUOTATION", issued) is None  # no ZA row keeps it


# ---------------------------------------------------------------------------------------------
# AC4: POPIA transfer rule in residency; the suggested cell unchanged


def test_ac4_popia_residency_rule() -> None:
    residency = PACK.residency
    assert residency is not None
    assert residency.suggested_cells == ("eu-1",)
    assert set(residency.suggested_cells) <= set(KNOWN_CELLS)
    assert [r.code for r in residency.rules] == list(NEW_RESIDENCY)

    popia = next(r for r in residency.rules if r.code == "POPIA_TRANSFERS")
    assert "s.72" in popia.legal_basis
    assert "Protection of Personal Information Act" in popia.legal_basis
    assert not popia.records_in_country
    assert popia.tenant_duty is not None
    assert "prior authorisation" in popia.tenant_duty
    for ground in ("adequate level of protection", "consents", "contract", "benefit"):
        assert ground in popia.summary
    _cites_with_access_date(popia)

    records = next(r for r in residency.rules if r.code == "RECORDS_IN_REPUBLIC")
    assert records.records_in_country
    assert records.authorisation is not None
    assert "s.101" in records.legal_basis
    _cites_with_access_date(records)

    keys = [k for k, _ in PACK.keyed_facts()]
    assert {f"residency:{c}" for c in NEW_RESIDENCY} <= set(keys)


# ---------------------------------------------------------------------------------------------
# AC5: the pack's contents are clean


def test_ac5_za_contents_clean() -> None:
    assert problems(get_pack("ZA")) == []
    # Every fact this ticket added is to verify; the verified tax treatment stays verified.
    statuses = {k: f.status for k, f in PACK.keyed_facts()}
    assert statuses["tax_treatment:EXPORT_ZERO_RATED"] is FactStatus.VERIFIED
    for key in (
        "calendar",
        *(f"retention:{c}" for c in NEW_RETENTION),
        *(f"residency:{c}" for c in NEW_RESIDENCY),
    ):
        assert statuses[key] is FactStatus.TO_VERIFY, key
    # Rows sharing a code would collide in the VERIFY register.
    keys = [k for k, _ in PACK.keyed_facts()]
    assert len(keys) == len(set(keys))
