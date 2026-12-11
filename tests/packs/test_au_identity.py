"""Australia pack, identity and records (#341): the ABN (modulus 89), the ACN, the GST and ICS
client registrations, customs and tax retention, APP 8 residency and the national calendar.
Synthetic numbers only, except the ABR's published example."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import holidays
import pytest

from app.core.constants import TradeDirection
from app.packs.au import PACK
from app.packs.au.facts import CUSTOMS_ACT_S240
from app.packs.au.identity import (
    abn_checksum_ok,
    acn_check_digit,
    ccid_check_letter,
    validate_abn,
    validate_acn,
    validate_ics_client,
)
from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from app.validators.result import Severity
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"
ABN_EXAMPLE = "51 824 753 556"  # ABR "Format of the ABN"


def make_abn(first9: str) -> str:
    """Build a valid ABN from nine digits by the algorithm: find the two leading check digits."""
    for lead in range(10, 100):
        candidate = f"{lead}{first9}"
        if abn_checksum_ok(candidate):
            return candidate
    raise AssertionError(first9)


def make_acn(first8: str) -> str:
    return f"{first8}{acn_check_digit(first8)}"


def make_ccid(letters: str, digits: str) -> str:
    return f"{letters}{digits}{ccid_check_letter(letters + digits)}"


# ---------------------------------------------------------------------------------------------
# AC1: ABN


@pytest.mark.parametrize(
    "first9",
    ["824753556", "004085616", "123456789", "987654321", "555000111", "100000001"],
)
def test_ac1_abn_valid_by_algorithm(first9: str) -> None:
    abn = make_abn(first9)
    ok = validate_abn(abn)
    assert (ok.ok, ok.value, ok.warnings) == (True, abn, ())
    spaced = f"{abn[:2]} {abn[2:5]} {abn[5:8]} {abn[8:]}"
    assert validate_abn(spaced).value == abn
    assert get_pack("AU").validate_tax_id("ABN", spaced).value == abn


def test_ac1_abn_published_example() -> None:
    ok = validate_abn(ABN_EXAMPLE)
    assert (ok.ok, ok.value) == (True, "51824753556")
    assert make_abn("824753556") == "51824753556"
    bad = validate_abn("51 824 753 557")
    assert bad.ok  # UNOFFICIAL: a mismatch warns, it never blocks
    assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    assert bad.warnings[0].severity is Severity.WARNING


@pytest.mark.parametrize("raw", ["51 824 753 557", "52 824 753 556", "11 111 111 111"])
def test_ac1_abn_bad_check_digits_warn(raw: str) -> None:
    bad = validate_abn(raw)
    assert bad.ok
    assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM]


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("5182475355", ValidationCode.TAX_ID_FORMAT),  # 10 digits
        ("518247535560", ValidationCode.TAX_ID_FORMAT),  # 12 digits
        ("51 824 753 55A", ValidationCode.TAX_ID_FORMAT),  # a letter
        ("ABCDEFGHIJK", ValidationCode.TAX_ID_FORMAT),
        ("", ValidationCode.REQUIRED),
    ],
)
def test_ac1_abn_invalid(raw: str, code: ValidationCode) -> None:
    bad = validate_abn(raw)
    assert (bad.ok, bad.code) == (False, code)


def test_ac1_abn_tax_id_type() -> None:
    abn = PACK.tax_id_type("abn")
    assert abn is not None
    assert abn.checksum is ChecksumStatus.UNOFFICIAL  # agents never mark an algorithm verified
    assert abn.on_trade_documents
    assert abn.hint == "11 digits, e.g. 51 824 753 556"
    assert PACK.registration_type("ABN") is not None  # a tax id is a registration too


# ---------------------------------------------------------------------------------------------
# AC2: ACN


@pytest.mark.parametrize("first8", ["00408561", "12345678", "98765432", "11111111", "00000000"])
def test_ac2_acn_valid(first8: str) -> None:
    acn = make_acn(first8)
    ok = validate_acn(acn)
    assert (ok.ok, ok.value, ok.warnings) == (True, acn, ())
    assert validate_acn(f"{acn[:3]} {acn[3:6]} {acn[6:]}").value == acn


def test_ac2_acn_published_third_party_example() -> None:
    assert validate_acn("004 085 616").warnings == ()
    assert acn_check_digit("00000000") == 0  # a complement of 10 reads as 0
    assert acn_check_digit("12345678") == 0
    assert acn_check_digit("00000010") == 8
    assert acn_check_digit("00000001") == 9


@pytest.mark.parametrize("acn", ["004085617", "123456781", "987654321"])
def test_ac2_acn_bad_check_digit_is_a_warning(acn: str) -> None:
    result = validate_acn(acn)
    assert result.ok  # UNOFFICIAL: a mismatch warns, it does not refuse
    assert [w.code for w in result.warnings] == [ValidationCode.TAX_ID_CHECKSUM]


@pytest.mark.parametrize("raw", ["00408561", "0040856160", "00408561A", "ABCDEFGHI"])
def test_ac2_acn_bad_shape(raw: str) -> None:
    bad = validate_acn(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert (validate_acn("").ok, validate_acn("").code) == (False, ValidationCode.REQUIRED)


def test_ac2_acn_tax_id_type() -> None:
    acn = PACK.tax_id_type("ACN")
    assert acn is not None
    assert acn.checksum is ChecksumStatus.UNOFFICIAL


# ---------------------------------------------------------------------------------------------
# AC3: GST and ICS client registrations


def test_ac3_registrations() -> None:
    types = {r.code: r for r in PACK.registrations}
    assert {"GST_REGISTRATION", "ICS_CLIENT"} <= set(types)
    assert PACK.validate_registration("gst_registration", ABN_EXAMPLE).value == "51824753556"
    gst = PACK.validate_registration("GST_REGISTRATION", "51 824 753 557")
    assert gst.ok
    assert [w.code for w in gst.warnings] == [ValidationCode.TAX_ID_CHECKSUM]
    assert not PACK.validate_registration("GST_REGISTRATION", "51 824 753 55A").ok
    assert not types["GST_REGISTRATION"].expires
    assert not types["ICS_CLIENT"].expires


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        (ABN_EXAMPLE, "51824753556"),
        ("AAA3333333A", "AAA3333333A"),  # the ABF's first CCID
        ("aaa 3333334 n", "AAA3333334N"),  # the second
        ("AAC3333333F", "AAC3333333F"),  # the 78125th
    ],
)
def test_ac3_ics_client_accepts_abn_or_ccid(raw: str, value: str) -> None:
    ok = validate_ics_client(raw)
    assert (ok.ok, ok.value) == (True, value)
    assert PACK.validate_registration("ICS_CLIENT", raw).value == value


def test_ac3_ccid_built_by_the_algorithm() -> None:
    for letters, digits in (("AAA", "3333333"), ("XYT", "9764763"), ("MPW", "6439467")):
        assert validate_ics_client(make_ccid(letters, digits)).ok


@pytest.mark.parametrize(
    "raw",
    ["AAA333333A", "BAA3333333A", "AAA3333303A", "5182475355", "", "12AB"],
)
def test_ac3_ics_client_rejects(raw: str) -> None:
    assert not validate_ics_client(raw).ok


@pytest.mark.parametrize("raw", ["AAA3333333C", "51 824 753 557"])
def test_ac3_ics_client_bad_check_warns(raw: str) -> None:
    result = validate_ics_client(raw)
    assert result.ok
    assert [w.code for w in result.warnings] == [ValidationCode.TAX_ID_CHECKSUM]


# ---------------------------------------------------------------------------------------------
# AC4: retention, residency, financial year, calendar


def test_ac4_retention_customs_and_tax() -> None:
    rules = {r.code: r for r in PACK.retention}
    assert {"CUSTOMS_IMPORT_DOCUMENTS", "CUSTOMS_EXPORT_DOCUMENTS", "TAX_RECORDS"} <= set(rules)
    imports, exports, tax = (
        rules["CUSTOMS_IMPORT_DOCUMENTS"],
        rules["CUSTOMS_EXPORT_DOCUMENTS"],
        rules["TAX_RECORDS"],
    )
    assert (imports.years, imports.start, imports.direction) == (
        5,
        StartEvent.IMPORT_ENTRY,
        TradeDirection.IMPORT,
    )
    assert (exports.years, exports.start, exports.direction) == (
        5,
        StartEvent.EXPORT,
        TradeDirection.EXPORT,
    )
    assert (tax.years, tax.direction) == (5, None)
    assert "s 240" in imports.legal_basis
    assert "s 240" in exports.legal_basis
    assert "s 262A" in tax.legal_basis
    assert CUSTOMS_ACT_S240 in imports.provenance.sources


def test_ac4_residency_app_8() -> None:
    assert PACK.residency is not None
    assert PACK.residency.suggested_cells == ("au-1",)
    (app8,) = [r for r in PACK.residency.rules if r.code == "APP_8"]
    assert not app8.records_in_country  # APP 8 has no localisation rule
    assert "APP 8" in app8.legal_basis
    assert "s 16C" in app8.legal_basis
    assert app8.tenant_duty


def test_ac4_financial_year_july_to_june() -> None:
    assert PACK.fiscal_year_start_month == 7


NATIONAL_2026 = {
    date(2026, 1, 1), date(2026, 1, 26), date(2026, 4, 3), date(2026, 4, 6),
    date(2026, 4, 25), date(2026, 12, 25), date(2026, 12, 26),
}  # fmt: skip
NATIONAL_2027 = {
    date(2027, 1, 1), date(2027, 1, 26), date(2027, 3, 26), date(2027, 3, 29),
    date(2027, 4, 25), date(2027, 12, 25), date(2027, 12, 26),
}  # fmt: skip


@pytest.mark.parametrize(("year", "national"), [(2026, NATIONAL_2026), (2027, NATIONAL_2027)])
def test_ac4_national_calendar(year: int, national: set[date]) -> None:
    cal = PACK.calendar_on(date(year, 6, 1))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "AU")
    assert cal.holiday_subdivision is None  # state holidays are not sourced per state
    assert national <= set(holidays.country_holidays("AU", years=year))
    au = calendar_for("AU", date(year, 6, 1))
    assert au.calendar_known
    assert au.holidays_known
    assert au.weekend == frozenset({5, 6})
    assert not any(au.is_business_day(d) for d in national if d.weekday() < 5)


# ---------------------------------------------------------------------------------------------
# AC5: provenance for every datum, register entries


def test_ac5_every_fact_has_provenance() -> None:
    pack = get_pack("AU")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:CUSTOMS_IMPORT_DOCUMENTS",
        "retention:CUSTOMS_EXPORT_DOCUMENTS",
        "retention:TAX_RECORDS",
        "residency:APP_8",
        "calendar",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:AU:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items if item.country == "AU"}
    assert {
        "AU-ABN",
        "AU-ACN",
        "AU-CCID",
        "AU-GST-REGISTRATION",
        "AU-ICS-CLIENT",
        "AU-FISCAL-YEAR",
        "AU-INVOICE-NUMBERING",
        "AU-APP-8",
        "AU-CALENDAR",
    } <= ids
