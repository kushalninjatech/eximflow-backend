"""Taiwan pack, identity and records (#144): the UBN with its divisible-by-5 rule, the BOFT
registration, the uniform invoice number, retention, residency and the 2026-2027 calendar.
Synthetic numbers only, built from the FIA notice's own worked examples and rule."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.registry import get_pack
from app.packs.tw import PACK
from app.packs.tw.identity import (
    UBN_NOTICE,
    ubn_checks_out,
    validate_ubn,
    validate_uniform_invoice_number,
)
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

WEIGHTS = (1, 2, 1, 2, 1, 2, 4, 1)

# The FIA attachment's worked examples (valid under the divisible-by-5 rule).
FIA_VALID = ["04595257", "04595252", "10458575", "10458574", "10458570"]
FIA_INVALID = ["04595253", "04595251", "10458571", "10458576", "10458572"]

# DGPA office calendars (read 2026-12-11), weekday holidays; no Saturday is a working day.
WEEKDAY_HOLIDAYS = {
    2026: [
        (1, 1), (2, 16), (2, 17), (2, 18), (2, 19), (2, 20), (2, 27), (4, 3), (4, 6), (5, 1),
        (6, 19), (9, 25), (9, 28), (10, 9), (10, 26), (12, 25),
    ],
    2027: [
        (1, 1), (2, 4), (2, 5), (2, 8), (2, 9), (2, 10), (3, 1), (4, 5), (4, 6), (4, 30),
        (6, 9), (9, 15), (9, 28), (10, 11), (10, 25), (12, 24), (12, 31),
    ],
}  # fmt: skip


def official_total(value: str, seventh: int | None = None) -> int:
    """The notice's Z: products written out, their digits added; `seventh` overrides the 7th
    digit's contribution (1 or 0 when the 7th digit is 7)."""
    total = 0
    for i, (d, w) in enumerate(zip(value, WEIGHTS, strict=True)):
        product = int(d) * w
        if i == 6 and seventh is not None:
            total += seventh
        else:
            total += sum(int(c) for c in str(product))
    return total


def official_valid(value: str) -> bool:
    if value[6] == "7":
        return any(official_total(value, s) % 5 == 0 for s in (1, 0))
    return official_total(value) % 5 == 0


def ubn(rng: random.Random, *, seventh: int | None = None) -> str:
    """A random valid UBN: seven random digits, then the last digit the official rule accepts."""
    while True:
        body = [rng.randint(0, 9) for _ in range(7)]
        if seventh is not None:
            body[6] = seventh
        elif body[6] == 7:
            continue
        head = "".join(map(str, body))
        for last in rng.sample(range(10), 10):
            if official_valid(head + str(last)):
                return head + str(last)


def ubn_not_seven(rng: random.Random) -> str:
    return ubn(rng)


def ubn_with_seven(rng: random.Random) -> str:
    return ubn(rng, seventh=7)


# ---------------------------------------------------------------------------------------------
# AC1: UBN


def test_ac1_ubn() -> None:
    rng = random.Random("tw-ubn")
    valid = FIA_VALID + [ubn(rng) for _ in range(20)] + [ubn(rng, seventh=7) for _ in range(20)]
    assert len(valid) >= 5
    for value in valid:
        assert official_valid(value), value
        ok = validate_ubn(value)
        assert (ok.ok, ok.value, ok.warnings) == (True, value, ()), value
        assert ubn_checks_out(value)
    assert sum(1 for v in valid if v[6] == "7") >= 5  # the 7th-digit-7 case

    # Invalid by the official rule: accepted with a warning (the algorithm is UNOFFICIAL).
    invalid = FIA_INVALID + [
        v[:-1] + str((int(v[-1]) + 1) % 10) for v in (ubn(rng) for _ in range(10))
    ]
    assert len(invalid) >= 5
    for value in invalid:
        assert not official_valid(value), value
        assert not ubn_checks_out(value)
        bad = validate_ubn(value)
        assert bad.ok, value
        assert [w.code for w in bad.warnings] == [ValidationCode.TAX_ID_CHECKSUM]

    # Spaces and dashes are ignored.
    assert validate_ubn(" 0459-5257 ").value == "04595257"
    # The old divisible-by-10 numbers stay valid.
    assert validate_ubn("04595257").warnings == ()


@pytest.mark.parametrize("raw", ["0459525", "045952577", "0459525A", "ABCDEFGH"])
def test_ac1_ubn_bad_shapes_are_errors(raw: str) -> None:
    bad = validate_ubn(raw)
    assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT)
    assert bad.errors[0].params["hint"] == "8 digits"


def test_ac1_ubn_tax_id_type() -> None:
    blank = validate_ubn("  ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    kind = PACK.tax_id_type("ubn")
    assert kind is not None
    assert kind.name == "Unified Business Number"
    assert kind.checksum is ChecksumStatus.UNOFFICIAL  # never VERIFIED
    assert get_pack("TW").validate_tax_id("UBN", "04595257").value == "04595257"


# ---------------------------------------------------------------------------------------------
# AC2: registrations and uniform invoice number


def test_ac2_registrations_numbering() -> None:
    pack = get_pack("TW")
    (boft,) = [r for r in pack.registrations if r.code == "BOFT_REGISTRATION"]
    assert boft.validator is None  # no published shape: free text
    assert boft.validate("  12345678  ").value == "12345678"
    assert not boft.validate("").ok
    assert pack.registration_type("UBN") is not None  # the tax id is a registration too

    for raw, value in [("AB12345678", "AB12345678"), ("ab-12345678", "AB12345678")]:
        ok = validate_uniform_invoice_number(raw)
        assert (ok.ok, ok.value) == (True, value)
    for raw in ["A12345678", "AB1234567", "AB123456789", "1212345678", "ABCDEFGHIJ"]:
        bad = validate_uniform_invoice_number(raw)
        assert (bad.ok, bad.code) == (False, ValidationCode.TAX_ID_FORMAT), raw
    assert validate_uniform_invoice_number("").code is ValidationCode.REQUIRED

    (rule,) = [n for n in pack.numbering if n.document == "CI"]
    assert rule.allows("INV-2026-0001")  # a commercial invoice is never blocked on a guessed shape
    assert "AB12345678" not in rule.rule  # the rule names the shape in words
    assert "8-digit" in rule.rule


# ---------------------------------------------------------------------------------------------
# AC3: retention, residency, calendar


def test_ac3_records_residency_calendar() -> None:
    pack = get_pack("TW")
    rules = {r.code: r for r in pack.retention}
    assert {"ACCOUNTING_BOOKS", "ACCOUNTING_VOUCHERS"} <= set(rules)
    assert (rules["ACCOUNTING_BOOKS"].years, rules["ACCOUNTING_VOUCHERS"].years) == (10, 5)
    for rule in rules.values():
        # counted from the closing of the year, never earlier than it
        assert rule.start is StartEvent.ANNUAL_RETURN_DUE
    assert {"CI", "CUSTOMS_DEC"} <= set(rules["ACCOUNTING_VOUCHERS"].document_types)

    assert pack.residency is not None
    assert pack.residency.suggested_cells == ("ap-1",)
    (pdpa,) = [r for r in pack.residency.rules if r.code == "PDPA_TRANSFERS"]
    assert not pdpa.records_in_country
    assert pdpa.authorisation is None  # the law names no approval route
    assert "art. 21" in pdpa.legal_basis

    cal = pack.calendar_on(date(2026, 12, 10))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "TW")
    assert any("make-up" in n for n in cal.notes)
    assert any("#970" in n for n in cal.notes)


@pytest.mark.parametrize("year", [2026, 2027])
def test_ac3_calendar_includes_official_holidays(year: int) -> None:
    tw = calendar_for("TW", date(year, 6, 1))
    assert tw.calendar_known
    assert tw.holidays_known
    assert tw.weekend == frozenset({5, 6})
    for month, day in WEEKDAY_HOLIDAYS[year]:
        assert not tw.is_business_day(date(year, month, day)), (month, day)
    # No make-up working Saturday in either DGPA calendar: every Saturday stays closed.
    for ordinal in range(date(year, 1, 1).toordinal(), date(year, 12, 31).toordinal() + 1):
        day = date.fromordinal(ordinal)
        if day.weekday() == 5:
            assert not tw.is_business_day(day), day


# ---------------------------------------------------------------------------------------------
# AC4: provenance


def test_ac4_provenance() -> None:
    pack = get_pack("TW")
    assert problems(pack) == []
    keys = dict(pack.keyed_facts())
    expected = {
        "retention:ACCOUNTING_BOOKS",
        "retention:ACCOUNTING_VOUCHERS",
        "numbering:CI",
        "residency:PDPA_TRANSFERS",
        "calendar",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    assert UBN_NOTICE in PACK.sources
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:TW:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "TW-UBN-CHECK",
        "TW-BOFT-REGISTRATION",
        "TW-RECORD-RETENTION",
        "TW-CUSTOMS-RECORDS",
        "TW-UNIFORM-INVOICE-NUMBER",
        "TW-PDPA-TRANSFERS",
        "TW-CALENDAR",
    } <= ids
