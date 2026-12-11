"""Malaysia pack, identity and records (#212). Synthetic numbers only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.packs.base import ChecksumStatus
from app.packs.facts import FactStatus, HolidaySource, StartEvent, Weekday
from app.packs.my import PACK
from app.packs.my.identity import validate_ssm_registration, validate_tin
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

REGISTER = Path(__file__).resolve().parents[2] / "docs" / "reference" / "verify_register.yaml"

GOOD_TINS = [
    "C2584563200",  # company
    "IG12345678901",  # individual
    "D1234567890",  # partnership
    "PT1234567890",  # LLP
    "CS12345670",  # co-operative
    "TA1234567890",  # trust body
    "F1234567890",  # association
    " c-2584563200 ",  # spaces, dashes and case ignored
]
BAD_TINS = [
    ("X123", ValidationCode.TAX_ID_PREFIX),  # unknown prefix
    ("ZZ1234567890", ValidationCode.TAX_ID_PREFIX),
    ("C25845632000000", ValidationCode.TAX_ID_FORMAT),  # 15 characters
    ("IG1234567890123", ValidationCode.TAX_ID_FORMAT),  # 15 characters
    ("C2584563201", ValidationCode.TAX_ID_FORMAT),  # a non-individual TIN ends in 0
    ("1234567890", ValidationCode.TAX_ID_FORMAT),  # no prefix
    ("C", ValidationCode.TAX_ID_FORMAT),  # no digits
    ("", ValidationCode.REQUIRED),
]


def test_ac1_tin_prefixes() -> None:
    assert len(GOOD_TINS) >= 5
    assert len(BAD_TINS) >= 5
    for raw in GOOD_TINS:
        ok = validate_tin(raw)
        assert ok.ok, raw
        assert ok.warnings == ()
        assert ok.value == raw.upper().replace(" ", "").replace("-", "")
        assert PACK.validate_tax_id("TIN", raw).ok
    for raw, code in BAD_TINS:
        bad = validate_tin(raw)
        assert (bad.ok, bad.code) == (False, code), raw
    # An individual TIN need not end in 0; the longest allowed TIN is 14 characters.
    assert validate_tin("IG12345678912").ok
    assert validate_tin("C1234567890120").ok
    assert not validate_tin("C12345678901230").ok
    tin = PACK.tax_id_type("tin")
    assert tin is not None
    # No check digit is published: format only, never a mismatch warning.
    assert tin.checksum is ChecksumStatus.NONE
    assert tin.on_trade_documents


def test_ac2_registrations() -> None:
    types = {r.code: r for r in PACK.registrations}
    assert {"SSM_REGISTRATION", "DAGANG_NET", "MYTRADELINK"} <= set(types)
    assert PACK.registration_type("TIN") is not None  # the tax id is a registration too
    ssm = types["SSM_REGISTRATION"]
    for raw in ("201901000005", "2019-0100-0005", "1312525-A", "1312525A"):
        assert ssm.validate(raw).ok, raw
    assert validate_ssm_registration("201901000005").value == "201901000005"
    for raw in ("20190100000", "2019010000055", "ABCDEFGHIJKL", "1312525-"):
        assert not ssm.validate(raw).ok, raw
    assert validate_ssm_registration("").code is ValidationCode.REQUIRED
    for code in ("DAGANG_NET", "MYTRADELINK"):
        assert types[code].validate("DN-0001234").ok
        assert not types[code].validate("  ").ok


def test_ac3_records_in_malaysia() -> None:
    (rule,) = [r for r in PACK.retention if r.code == "BUSINESS_RECORDS"]
    assert rule.years == 7
    # The Act counts from the end of the year the income relates to, never earlier.
    assert rule.start is StartEvent.END_OF_TAX_YEAR
    assert "s.82(1)(a)" in rule.legal_basis
    assert {"CI", "CUSTOMS_DEC"} <= set(rule.document_types)
    assert rule.provenance.sources
    assert rule.status is FactStatus.TO_VERIFY

    assert PACK.residency is not None
    assert "my-1" in PACK.residency.suggested_cells
    (records,) = [r for r in PACK.residency.rules if r.code == "ITA_RECORDS_IN_MALAYSIA"]
    assert records.records_in_country
    assert "s.82(8)" in records.legal_basis
    assert records.authorisation is not None
    assert "s.82(4)" in records.authorisation
    assert "my-1" in records.summary
    assert all(s.startswith("https://") for s in records.provenance.sources)


def test_ac4_pdpa_calendar() -> None:
    assert PACK.residency is not None
    (pdpa,) = [r for r in PACK.residency.rules if r.code == "PDPA_TRANSFERS"]
    assert not pdpa.records_in_country
    assert "s.129" in pdpa.legal_basis
    assert "A1727" in pdpa.legal_basis
    assert "whitelist" in pdpa.summary

    cal = PACK.calendar_on(date(2026, 12, 11))
    assert cal is not None
    assert cal.weekend == (Weekday.SAT, Weekday.SUN)
    assert (cal.holiday_source, cal.holiday_country) == (HolidaySource.PYTHON_HOLIDAYS, "MY")
    assert any("State holidays are not modelled" in n for n in cal.notes)

    my = calendar_for("MY", date(2026, 6, 1))
    assert my.calendar_known
    assert my.holidays_known
    assert my.weekend == frozenset({5, 6})
    # Federal holidays on a weekday that the package knows must stop the clock. Deepavali
    # (9 Nov 2026 observed, 28 Oct 2027) is a known package gap, listed in the calendar notes.
    required = [
        date(2026, 2, 17),
        date(2026, 3, 20),
        date(2026, 5, 1),
        date(2026, 5, 27),
        date(2026, 6, 1),
        date(2026, 6, 17),
        date(2026, 8, 25),
        date(2026, 8, 31),
        date(2026, 9, 16),
        date(2026, 12, 25),
        date(2027, 2, 8),
        date(2027, 3, 10),
        date(2027, 3, 11),
        date(2027, 5, 17),
        date(2027, 5, 20),
        date(2027, 6, 7),
        date(2027, 8, 16),
        date(2027, 8, 31),
        date(2027, 9, 16),
        date(2027, 12, 25),
    ]
    working = [d for d in required if d.weekday() < 5 and calendar_for("MY", d).is_business_day(d)]
    assert working == []
    assert any("Deepavali" in n for n in cal.notes)


def test_every_fact_has_provenance_and_register_entry() -> None:
    assert problems(PACK) == []
    keys = dict(get_pack("MY").keyed_facts())
    expected = {
        "retention:BUSINESS_RECORDS",
        "residency:ITA_RECORDS_IN_MALAYSIA",
        "residency:PDPA_TRANSFERS",
        "calendar",
    }
    assert expected <= set(keys)
    for key in expected:
        fact = keys[key]
        assert fact.status is FactStatus.TO_VERIFY, key  # agents never mark a fact verified
        assert all(s.startswith("https://") for s in fact.provenance.sources), key
    register = vr.load_register(REGISTER)
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    assert {f"pack:MY:{k}" for k in expected} <= anchored
    ids = {item.id for item in register.items}
    assert {
        "MY-TIN-SHAPE",
        "MY-SSM-REGISTRATION",
        "MY-DAGANG-MYTRADELINK",
        "MY-BUSINESS-RECORDS",
        "MY-RECORDS-IN-MALAYSIA",
        "MY-PDPA-TRANSFERS",
        "MY-CALENDAR",
    } <= ids


@pytest.mark.parametrize("raw", ["C2584563200", "IG12345678901"])
def test_tin_roundtrip_through_pack(raw: str) -> None:
    assert get_pack("MY").validate_tax_id("TIN", raw).value == raw
