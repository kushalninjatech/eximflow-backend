"""Japan pack, identity and records (#117): the qualified invoice issuer number, the NACCS
trader code, corporation tax retention, APPI residency and the 2026-2027 calendar. Synthetic
numbers only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import holidays
import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.jp.corporate import corporate_number_check_digit
from app.packs.jp.facts import HOLIDAYS_2026_2027
from app.packs.jp.identity import validate_qualified_invoice_number
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

# Cabinet Office "National holidays for 2026 and 2027" (read 2026-12-11), substitutes included.
OFFICIAL = {
    2026: {
        date(2026, 1, 1), date(2026, 1, 12), date(2026, 2, 11), date(2026, 2, 23),
        date(2026, 3, 20), date(2026, 4, 29), date(2026, 5, 3), date(2026, 5, 4),
        date(2026, 5, 5), date(2026, 5, 6), date(2026, 7, 20), date(2026, 8, 11),
        date(2026, 9, 21), date(2026, 9, 22), date(2026, 9, 23), date(2026, 10, 12),
        date(2026, 11, 3), date(2026, 11, 23),
    },
    2027: {
        date(2027, 1, 1), date(2027, 1, 11), date(2027, 2, 11), date(2027, 2, 23),
        date(2027, 3, 21), date(2027, 3, 22), date(2027, 4, 29), date(2027, 5, 3),
        date(2027, 5, 4), date(2027, 5, 5), date(2027, 7, 19), date(2027, 8, 11),
        date(2027, 9, 20), date(2027, 9, 23), date(2027, 10, 11), date(2027, 11, 3),
        date(2027, 11, 23),
    },
}  # fmt: skip
SUBSTITUTES = {date(2026, 5, 6), date(2026, 9, 22), date(2027, 3, 22)}


def _corporate(base12: str) -> str:
    return str(corporate_number_check_digit(base12)) + base12


CORP = _corporate("234567890123")
T_NUMBER = "T" + CORP


# ---------------------------------------------------------------------------------------------
# AC1: qualified invoice issuer number


def test_ac1_t_number() -> None:
    ok = validate_qualified_invoice_number(T_NUMBER)
    assert (ok.ok, ok.value, ok.warnings) == (True, T_NUMBER, ())
    assert validate_qualified_invoice_number(f" t-{CORP[:6]} {CORP[6:]} ").value == T_NUMBER
    pack = get_pack("JP")
    assert pack.validate_registration("QUALIFIED_INVOICE_ISSUER", T_NUMBER).value == T_NUMBER
    kind = pack.tax_id_type("QUALIFIED_INVOICE_ISSUER")
    assert kind is not None
    assert kind.on_trade_documents
    assert kind.checksum is ChecksumStatus.UNOFFICIAL


@pytest.mark.parametrize("raw", [CORP, "T" + CORP[:-1], "T" + CORP + "1", "X" + CORP, "T12345"])
def test_ac1_t_number_bad_shape(raw: str) -> None:
    bad = validate_qualified_invoice_number(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert "T followed by 13 digits" in str(bad.errors[0].params["hint"])


def test_ac1_t_number_blank() -> None:
    blank = validate_qualified_invoice_number("  ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)


def test_ac1_bad_check_digit_warns_and_never_blocks() -> None:
    """A sole proprietor's 13 digits are not a Corporate Number (NTA), so the check digit of the
    Corporate Number can only warn."""
    wrong = "T" + str(int(CORP[0]) % 9 + 1) + CORP[1:]
    result = validate_qualified_invoice_number(wrong)
    assert result.ok
    assert result.value == wrong
    assert [w.code for w in result.warnings] == [ValidationCode.TAX_ID_CHECKSUM]


# ---------------------------------------------------------------------------------------------
# AC2: NACCS trader code


def test_ac2_naccs_code() -> None:
    pack = get_pack("JP")
    kind = pack.registration_type("NACCS_TRADER_CODE")
    assert kind is not None
    assert kind.validator is None  # no published shape was read: free text
    assert not kind.expires
    assert pack.validate_registration("NACCS_TRADER_CODE", "  1AB2C ").value == "1AB2C"
    blank = pack.validate_registration("NACCS_TRADER_CODE", " ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    assert any(r.code == "QUALIFIED_INVOICE_ISSUER" for r in pack.registration_types())


# ---------------------------------------------------------------------------------------------
# AC3: retention


def test_ac3_retention() -> None:
    rules = {r.code: r for r in get_pack("JP").retention}
    assert {
        "IMPORT_BOOKS",
        "IMPORT_DOCUMENTS",
        "EXPORT_RECORDS",
        "EXPORT_TAX_EVIDENCE",
        "CORPORATION_TAX_BOOKS",
        "CORPORATION_TAX_LOSS_YEAR_BOOKS",
    } <= set(rules)
    assert [(rules[c].years) for c in ("IMPORT_BOOKS", "IMPORT_DOCUMENTS", "EXPORT_RECORDS")] == [
        7,
        5,
        5,
    ]
    assert rules["EXPORT_TAX_EVIDENCE"].years == 7
    books = rules["CORPORATION_TAX_BOOKS"]
    assert (books.years, books.start) == (7, StartEvent.ANNUAL_RETURN_DUE)
    assert "art. 59" in books.legal_basis
    loss = rules["CORPORATION_TAX_LOSS_YEAR_BOOKS"]
    assert (loss.years, loss.start) == (10, StartEvent.ANNUAL_RETURN_DUE)
    assert "art. 26-3" in loss.legal_basis
    for rule in rules.values():
        assert rule.provenance.sources, rule.code
    assert all(s.startswith("https://") for r in (books, loss) for s in r.provenance.sources)


# ---------------------------------------------------------------------------------------------
# AC4: residency and calendar


def test_ac4_residency_calendar() -> None:
    pack = get_pack("JP")
    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (appi,) = [r for r in pack.residency.rules if r.code == "APPI_TRANSFERS"]
    assert not appi.records_in_country
    assert appi.authorisation is None
    assert "art. 28" in appi.legal_basis
    assert appi.provenance.sources

    cal = pack.calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "JP")
    assert HOLIDAYS_2026_2027 in cal.provenance.sources
    assert any("substitute" in n for n in cal.notes)


@pytest.mark.parametrize("year", [2026, 2027])
def test_ac4_calendar_includes_the_official_holidays(year: int) -> None:
    official = OFFICIAL[year]
    package = set(holidays.country_holidays("JP", years=year))
    assert official <= package  # included, not equal: the package may add days
    jp = calendar_for("JP", date(year, 6, 1))
    assert jp.calendar_known
    assert jp.holidays_known
    assert jp.weekend == frozenset({5, 6})
    working = {d for d in official if d.weekday() < 5}
    assert {d for d in working if jp.is_business_day(d)} == set()
    assert {d for d in SUBSTITUTES if d.year == year} <= package


# ---------------------------------------------------------------------------------------------
# AC5: provenance for every datum


def test_ac5_provenance() -> None:
    pack = get_pack("JP")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    new = {
        "retention:CORPORATION_TAX_BOOKS",
        "retention:CORPORATION_TAX_LOSS_YEAR_BOOKS",
        "calendar",
    }
    assert new <= set(keys)
    for key in new:
        assert keys[key].status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in keys[key].provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:JP:{k}" for k in new} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "JP-QUALIFIED-INVOICE-NUMBER",
        "JP-NACCS-TRADER-CODE",
        "JP-CORPORATION-TAX-RETENTION",
        "JP-HOLIDAY-CALENDAR",
        "JP-INVOICE-NUMBERING",
    } <= ids
