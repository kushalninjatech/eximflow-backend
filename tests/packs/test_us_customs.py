"""US customs schemas (#176): the EEI (ITN, the $2,500 low-value exemption per Schedule B number,
licensed lines, the Canada exemption), the entry (CBP Form 3461) and entry summary (CBP Form 7501)
with the 10-working-day summary deadline, and the ISF. Hermetic."""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.base import DeclarationType
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    validate_declaration,
)
from app.packs.facts import DayCount, FactStatus, StartEvent
from app.packs.registry import get_pack
from app.packs.us import customs, facts
from app.services.calendars import calendar_for, due_date
from scripts import verify_report as vr
from tests.packs import pack_contents

US = get_pack("US")


def _type(code: str) -> DeclarationType:
    found = declaration_type(US, code)
    assert found is not None
    return found


EEI = _type("EEI")
ENTRY = _type("CBP_3461")
SUMMARY = _type("CBP_7501")
ISF = _type("ISF")
CHEMICAL = "2914110000"
OTHER = "8471300100"


def _line(n: int, value: str, schedule_b: str = CHEMICAL, **data: Any) -> LineInput:
    return LineInput(
        n,
        "Synthetic ketone",
        None,
        Decimal("100"),
        "KGM",
        Decimal(value),
        {"schedule_b": schedule_b, "value_usd": value, "origin": "D", **data},
    )


def _eei(*lines: LineInput, number: str | None = None, **data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.EXPORT,
        number=number,
        declaration_date=date(2026, 12, 1) if number else None,
        customs_office="5301",
        value_basis="FOB",
        currency="USD",
        base_currency="USD",
        data={"destination_country": "DE", "usppi_ein": "12-3456789", **data},
        lines=lines,
    )


def _check(dtype: DeclarationType, d: DeclarationInput) -> tuple[DeclarationIssue, ...]:
    issues, _, _ = validate_declaration(US, dtype, d)
    return issues


def _errors(dtype: DeclarationType, d: DeclarationInput) -> set[tuple[str, str]]:
    return {(i.field, i.code) for i in _check(dtype, d) if i.severity is IssueSeverity.ERROR}


def _warnings(dtype: DeclarationType, d: DeclarationInput) -> set[tuple[str, str]]:
    return {(i.field, i.code) for i in _check(dtype, d) if i.severity is IssueSeverity.WARNING}


# ------------------------------------------------------------------------------------- AC1


def test_ac1_itn_shape_and_date() -> None:
    line = _line(1, "5000.00", licence_code="C33")
    assert _errors(EEI, _eei(line, number="X20261201123456")) == set()
    month_13 = _errors(EEI, _eei(line, number="X20261301123456"))
    assert month_13 == {("number", "itn_date")}
    assert _errors(EEI, _eei(line, number="Y20261201123456")) == {("number", "number_format")}
    assert customs.itn_date("X20261201123456") == date(2026, 12, 1)
    assert customs.itn_date("X20261301123456") is None
    assert customs.itn_date("X20260229123456") is None  # 2026 is not a leap year


@pytest.mark.parametrize(
    "number",
    ["x20261201123456", "X2026120112345", "X202612011234567", "AES X20261201123456", "X2026-12-01"],
)
def test_itn_shapes_refused(number: str) -> None:
    line = _line(1, "5000.00", licence_code="C33")
    assert ("number", "number_format") in _errors(EEI, _eei(line, number=number))


def test_proof_of_filing_citation_and_facts() -> None:
    d = _eei(_line(1, "5000.00", licence_code="C33"), number="X20261201123456", routed_export=True)
    found = facts_of(EEI, d, frozenset({CustomsEffect.CLEARED}))
    assert found["proof_of_filing"] == "AES X20261201123456"
    assert found["eei_required"] is True
    assert found["routed_export"] is True
    assert found["aes_accepted"] is True
    assert found["exported"] is False
    assert found["exemption_legend"] is None


# ------------------------------------------------------------------------------------- AC2


def test_ac2_low_value_exemption_per_schedule_b() -> None:
    # Two lines of one Schedule B number sum to 2,600 USD: an ITN is required.
    over = _eei(_line(1, "1500.00"), _line(2, "1100.00"))
    assert _errors(EEI, over) == {("lines.1.data.value_usd", "itn_required")}
    # The low-value legend doesn't cover it either.
    cited = replace(over, data={**over.data, "exemption_citation": "30.37(a)"})
    assert _errors(EEI, cited) == {("lines.1.data.value_usd", "itn_required")}
    # With the ITN it is valid.
    assert (
        _errors(EEI, _eei(_line(1, "1500.00"), _line(2, "1100.00"), number="X20261201123456"))
        == set()
    )
    # 2,400 USD, no licence: valid without an ITN, with a "not required" notice.
    under = _eei(_line(1, "2400.00", licence_code="C33"))
    assert _errors(EEI, under) == set()
    assert ("data.exemption_citation", "eei_not_required") in _warnings(EEI, under)
    found = facts_of(EEI, under, frozenset())
    assert found["eei_required"] is False


def test_low_value_limit_is_inclusive_and_per_schedule_b() -> None:
    at_limit = _eei(_line(1, "2500.00", licence_code="C33"))
    assert _errors(EEI, at_limit) == set()
    just_over = _eei(_line(1, "2500.01", licence_code="C33"))
    assert _errors(EEI, just_over) == {("lines.1.data.value_usd", "itn_required")}
    # Different Schedule B numbers are not summed: 2,000 + 2,000 needs no ITN.
    split = _eei(
        _line(1, "2000.00", licence_code="C33"),
        _line(2, "2000.00", schedule_b=OTHER, licence_code="C33"),
    )
    assert _errors(EEI, split) == set()


def test_only_the_schedule_b_numbers_over_the_limit_are_flagged() -> None:
    d = _eei(
        _line(1, "1000.00", licence_code="C33"),
        _line(2, "3000.00", schedule_b=OTHER, licence_code="C33"),
    )
    assert _errors(EEI, d) == {("lines.2.data.value_usd", "itn_required")}


def test_domestic_and_foreign_origin_are_tested_separately() -> None:
    # #497, option A/C (15 CFR 30.37(a)): each origin of one Schedule B number on its own.
    split = _eei(
        _line(1, "1500.00", licence_code="C33"),
        _line(2, "1500.00", licence_code="C33", origin="F"),
    )
    assert _errors(EEI, split) == set()
    domestic_over = _eei(
        _line(1, "2600.00", licence_code="C33"),
        _line(2, "100.00", licence_code="C33", origin="F"),
    )
    assert _errors(EEI, domestic_over) == {("lines.1.data.value_usd", "itn_required")}


def test_schedule_b_is_normalised_before_summing() -> None:
    d = _eei(_line(1, "1500.00"), _line(2, "1100.00", schedule_b="2914.11.0000"))
    issues, _, line_data = validate_declaration(US, EEI, d)
    assert line_data[1]["schedule_b"] == CHEMICAL
    assert {(i.field, i.code) for i in issues if i.severity is IssueSeverity.ERROR} == {
        ("lines.1.data.value_usd", "itn_required")
    }


def test_another_exemption_covers_a_line_over_the_limit() -> None:
    d = _eei(_line(1, "9000.00", licence_code="C33"), exemption_citation="30.37(q)")
    assert _errors(EEI, d) == set()
    found = facts_of(EEI, d, frozenset())
    assert found["exemption_legend"] == "NOEEI § 30.37(q)"
    assert found["eei_required"] is False


def test_itn_and_exemption_together_refused() -> None:
    d = _eei(_line(1, "100.00"), number="X20261201123456", exemption_citation="30.37(a)")
    assert ("data.exemption_citation", "itn_and_exemption") in _errors(EEI, d)


def test_unstated_licence_code_warns_when_relying_on_the_exemption() -> None:
    d = _eei(_line(1, "100.00"))
    assert ("lines.1.data.licence_code", "licence_code_unstated") in _warnings(EEI, d)


def test_value_usd_differing_from_the_declared_value_warns() -> None:
    line = replace(_line(1, "1000.00", licence_code="C33"), value=Decimal("3000.00"))
    d = _eei(line)
    assert ("lines.1.data.value_usd", "value_usd_differs") in _warnings(EEI, d)
    # In another currency the two values differ by design.
    assert ("lines.1.data.value_usd", "value_usd_differs") not in _warnings(
        EEI, replace(d, currency="EUR", exchange_rate=Decimal("1.1"))
    )
    assert ("lines.1.data.value_usd", "value_usd_differs") not in _warnings(
        EEI, _eei(_line(1, "1000.00", licence_code="C33"))
    )


def test_unknown_exemption_citation_refused() -> None:
    d = _eei(_line(1, "100.00"), exemption_citation="30.37(e)")  # reserved
    assert ("data.exemption_citation", "field_invalid") in _errors(EEI, d)


# ------------------------------------------------------------------------------------- AC3


def test_ac3_licensed_line_requires_itn() -> None:
    licensed = _eei(
        _line(
            1,
            "1000.00",
            licence_code="C30",
            eccn="3A090",
            licence_number="D123456",
            licence_value_usd="1000.00",
        )
    )
    assert _errors(EEI, licensed) == {("lines.1.data.licence_code", "itn_required_licence")}
    # No exemption legend covers a licensed line, the low-value one included.
    for citation in ("30.37(a)", "30.36"):
        cited = replace(licensed, data={**licensed.data, "exemption_citation": citation})
        assert ("lines.1.data.licence_code", "itn_required_licence") in _errors(EEI, cited)
    with_itn = _eei(
        _line(
            1,
            "1000.00",
            licence_code="C30",
            eccn="3A090",
            licence_number="D123456",
            licence_value_usd="1000.00",
        ),
        number="X20261201123456",
    )
    assert _errors(EEI, with_itn) == set()
    found = facts_of(EEI, licensed, frozenset())
    assert found["eei_required"] is True
    assert found["licensed"] is True


@pytest.mark.parametrize("code", ["S05", "T10", "OPA", "N01", "C40"])
def test_any_code_other_than_nlr_requires_itn(code: str) -> None:
    d = _eei(_line(1, "10.00", licence_code=code))
    assert ("lines.1.data.licence_code", "itn_required_licence") in _errors(EEI, d)


def test_eccn_required_or_refused_by_licence_code() -> None:
    itn = "X20261201123456"
    no_eccn = _eei(
        _line(
            1, "100.00", licence_code="C30", licence_number="D123456", licence_value_usd="1000.00"
        ),
        number=itn,
    )
    assert _errors(EEI, no_eccn) == {("lines.1.data.eccn", "eccn_required")}
    nlr = _eei(_line(1, "100.00", licence_code="C33"), number=itn)
    assert _errors(EEI, nlr) == set()
    doe = _eei(_line(1, "100.00", licence_code="E01", eccn="EAR99"), number=itn)
    assert _errors(EEI, doe) == {("lines.1.data.eccn", "eccn_not_allowed")}


@pytest.mark.parametrize(("raw", "ok"), [("3a090", True), ("EAR99", True), ("3F090", False),
                                         ("EAR9", False)])  # fmt: skip
def test_eccn_shape(raw: str, ok: bool) -> None:
    d = _eei(_line(1, "100.00", licence_code="C30", eccn=raw), number="X20261201123456")
    assert (("lines.1.data.eccn", "field_invalid") in _errors(EEI, d)) is not ok


# ------------------------------------------------------------------------- Canada (30.36)


def test_canada_exemption() -> None:
    to_canada = _eei(
        _line(1, "9000.00", licence_code="C33"),
        destination_country="CA",
        exemption_citation="30.36",
    )
    assert _errors(EEI, to_canada) == set()
    elsewhere = replace(to_canada, data={**to_canada.data, "destination_country": "MX"})
    assert ("data.exemption_citation", "canada_exemption_destination") in _errors(EEI, elsewhere)
    onward = replace(to_canada, data={**to_canada.data, "onward_from_canada": True})
    assert ("data.onward_from_canada", "canada_exemption_onward") in _errors(EEI, onward)


def test_canada_without_the_legend_still_needs_it_over_the_limit() -> None:
    d = _eei(_line(1, "9000.00", licence_code="C33"), destination_country="CA")
    assert _errors(EEI, d) == {("lines.1.data.value_usd", "itn_required")}


def test_eei_fields_are_checked() -> None:
    d = _eei(_line(1, "100.00", licence_code="C33"), usppi_ein="00-1234567")
    assert ("data.usppi_ein", "field_invalid") in _errors(EEI, d)
    no_destination = replace(d, data={"usppi_ein": "12-3456789"})
    assert ("data.destination_country", "field_required") in _errors(EEI, no_destination)
    bad_port = replace(_eei(_line(1, "100.00", licence_code="C33")), customs_office="NYC")
    assert ("customs_office", "office_format") in _errors(EEI, bad_port)


def test_eei_events() -> None:
    assert EEI.schema is not None
    accepted = EEI.schema.event("accepted")
    assert accepted is not None
    assert accepted.effect is CustomsEffect.CLEARED
    assert accepted.ref_required
    assert accepted.ref_label == "ITN"
    exported = EEI.schema.event("exported")
    assert exported is not None
    assert exported.effect is CustomsEffect.EXITED
    amendment = EEI.schema.event("amendment")
    assert amendment is not None
    assert amendment.effect is CustomsEffect.AMENDED


# ------------------------------------------------------------------------------------- AC4


def _entry(number: str | None = "B76-0324527-8", **data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.IMPORT,
        number=number,
        declaration_date=date(2026, 12, 4) if number else None,
        customs_office="1001",
        value_basis="FOB",
        currency="USD",
        base_currency="USD",
        data={"importer_number": "12-3456789", "entry_type": "01", **data},
    )


@pytest.mark.parametrize("dtype", [ENTRY, SUMMARY], ids=["3461", "7501"])
def test_ac4_entry_number_and_importer_number(dtype: DeclarationType) -> None:
    assert _errors(dtype, _entry()) == set()
    assert _warnings(dtype, _entry()) == set()
    # CBP Form 7501 Appendix 1's second example, without hyphens.
    assert _errors(dtype, _entry("RO710100353")) == set()
    for bad in ("B76-0324527", "B7-60324527-8", "B76-03245X7-8"):
        assert ("number", "number_format") in _errors(dtype, _entry(bad))
    # A wrong check digit warns (filers may use a check digit factor).
    assert _warnings(dtype, _entry("B76-0324527-9")) == {("number", "entry_check_digit")}
    # Importer number: EIN, EIN with suffix, CBP-assigned; SSN-shaped and bad prefixes refused.
    _, data, _ = validate_declaration(US, dtype, _entry(importer_number="12-3456789-A1"))
    assert data["importer_number"] == "123456789A1"
    _, data, _ = validate_declaration(US, dtype, _entry(importer_number="261001-12345"))
    assert data["importer_number"] == "261001-12345"
    # Eleven digits without a hyphen are the EIN with a numeric suffix, not a CBP number.
    _, data, _ = validate_declaration(US, dtype, _entry(importer_number="12345678901"))
    assert data["importer_number"] == "12345678901"
    for bad in ("123-45-6789", "00-1234567", "12-3456789-IO"):
        found = _errors(dtype, _entry(importer_number=bad))
        assert ("data.importer_number", "field_invalid") in found, bad
    assert ("data.importer_number", "field_required") in _errors(
        dtype, replace(_entry(), data={"entry_type": "01"})
    )


def test_ac4_entry_summary_ten_working_days() -> None:
    deadline = customs.ENTRY_SUMMARY_DEADLINE
    assert deadline.days == 10
    assert deadline.day_count is DayCount.WORKING
    assert deadline.start is StartEvent.IMPORT_ENTRY
    calendar = calendar_for("US", date(2026, 11, 20))
    assert calendar.calendar_known
    assert calendar.holidays_known
    # Entry on Friday 20 Nov 2026: Thanksgiving (26 Nov) and two weekends are skipped.
    assert due_date(deadline, date(2026, 11, 20), calendar) == date(2026, 12, 7)
    # Entry on Monday 14 Dec 2026: Christmas (Friday 25 Dec) is skipped.
    assert due_date(deadline, date(2026, 12, 14), calendar) == date(2026, 12, 29)
    # No holiday in between: two calendar weeks.
    assert due_date(deadline, date(2026, 10, 14), calendar) == date(2026, 10, 28)
    # The summary can't predate its entry.
    early = replace(_entry(entry_date="2026-12-07"), declaration_date=date(2026, 12, 4))
    assert _errors(SUMMARY, early) == {("data.entry_date", "summary_before_entry")}
    same_day = _entry(entry_date="2026-12-04")
    assert _errors(SUMMARY, same_day) == set()
    found = facts_of(SUMMARY, same_day, frozenset())
    assert found["entry_date"] == "2026-12-04"
    assert found["entry_number"] == "B76-0324527-8"


def test_entry_check_digit_formula() -> None:
    assert customs.entry_check_digit("B76-0324527-8") == 8
    assert customs.entry_check_digit("RO7-1010035") == 3
    assert customs.entry_check_digit("not a number") is None
    # Letters map A-I, J-R to 1-9 and S-Z to 2-9: Z (9) and S (2).
    assert customs.entry_check_digit("Z00-0000000") == (10 - 9 % 10) % 10
    assert customs.entry_check_digit("0S0-0000000") == (10 - 4 % 10) % 10


def test_entry_type_and_port_checked() -> None:
    assert ("data.entry_type", "field_invalid") in _errors(ENTRY, _entry(entry_type="99"))
    bad_port = replace(_entry(), customs_office="10-01")
    assert ("customs_office", "office_format") in _errors(SUMMARY, bad_port)


def test_entry_events_release_clears() -> None:
    for dtype in (ENTRY, SUMMARY):
        assert dtype.schema is not None
        assert dtype.schema.event("amendment") is not None
    assert ENTRY.schema is not None
    release = ENTRY.schema.event("release")
    assert release is not None
    assert release.effect is CustomsEffect.CLEARED
    # The summary has its own event, its acceptance; CBP's release stays on the entry, so one
    # import isn't released twice.
    assert SUMMARY.schema is not None
    assert SUMMARY.schema.event("release") is None
    accepted = SUMMARY.schema.event("summary_accepted")
    assert accepted is not None
    assert accepted.effect is CustomsEffect.CLEARED
    assert accepted.name == "Entry summary accepted by CBP"
    found = facts_of(SUMMARY, _entry(), frozenset({CustomsEffect.CLEARED}))
    assert found["summary_accepted"] is True
    assert facts_of(ENTRY, _entry(), frozenset({CustomsEffect.CLEARED}))["released"] is True


@pytest.mark.parametrize("dtype", [ENTRY, SUMMARY], ids=["3461", "7501"])
def test_entry_number_is_matched_in_one_form(dtype: DeclarationType) -> None:
    assert customs.entry_number_canonical("B7603245278") == "B76-0324527-8"
    assert customs.entry_number_canonical("B76-0324527-8") == "B76-0324527-8"
    assert customs.entry_number_canonical("B760324527-8") == "B76-0324527-8"
    with_hyphens = facts_of(dtype, _entry("B76-0324527-8"), frozenset())
    without = facts_of(dtype, _entry("B7603245278"), frozenset())
    assert with_hyphens["entry_number"] == without["entry_number"] == "B76-0324527-8"


def test_summary_dated_after_ten_weekdays_warns() -> None:
    assert customs.weekdays_after(date(2026, 11, 20), 10) == date(2026, 12, 4)
    # Entry Wednesday 14 Oct 2026, no holiday in between: due Wednesday 28 Oct.
    on_time = replace(_entry(entry_date="2026-10-14"), declaration_date=date(2026, 10, 28))
    assert _warnings(SUMMARY, on_time) == set()
    late = replace(on_time, declaration_date=date(2026, 10, 29))
    assert _warnings(SUMMARY, late) == {("declaration_date", "summary_may_be_late")}
    assert _errors(SUMMARY, late) == set()
    # Entry Fri 20 Nov: the calendar due date is 7 Dec (Thanksgiving); a summary on 7 Dec warns
    # (weekdays only, the message says a holiday moves it later), one on 4 Dec doesn't.
    thanksgiving = replace(_entry(entry_date="2026-11-20"), declaration_date=date(2026, 12, 4))
    assert _warnings(SUMMARY, thanksgiving) == set()
    # The warning is never silent when the summary is past the real (calendar) due date.
    calendar = calendar_for("US", date(2026, 11, 20))
    real_due = due_date(customs.ENTRY_SUMMARY_DEADLINE, date(2026, 11, 20), calendar)
    past_due = replace(thanksgiving, declaration_date=real_due + timedelta(days=1))
    assert ("declaration_date", "summary_may_be_late") in _warnings(SUMMARY, past_due)


# ------------------------------------------------------------------------------------- ISF


def _isf(**data: Any) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.IMPORT,
        data={
            "seller": "Synthetic Seller Co, Shanghai",
            "buyer": "Synthetic Buyer LLC, Savannah",
            "importer_number": "12-3456789",
            "consignee_number": "12-3456789",
            "ship_to": "Synthetic Warehouse, Savannah",
            "container_stuffing_location": "Synthetic CFS, Shanghai",
            "consolidator": "Synthetic Consolidator Ltd",
            **data,
        },
        lines=(
            LineInput(
                1,
                "Synthetic fasteners",
                data={
                    "manufacturer": "Synthetic Factory, Ningbo",
                    "country_of_origin": "CHN",
                    "htsus": "7318.15",
                },
            ),
        ),
    )


def test_isf_elements() -> None:
    issues, data, lines = validate_declaration(US, ISF, _isf())
    assert issues == ()
    assert lines[0]["country_of_origin"] == "CN"
    assert lines[0]["htsus"] == "731815"
    assert data["importer_number"] == "123456789"
    missing = replace(_isf(), data={k: v for k, v in _isf().data.items() if k != "seller"})
    assert ("data.seller", "field_required") in _errors(ISF, missing)
    late = _isf(container_stuffing_location=None, consolidator=None)
    assert _errors(ISF, late) == set()
    assert _warnings(ISF, late) == {
        ("data.container_stuffing_location", "isf_element_pending"),
        ("data.consolidator", "isf_element_pending"),
    }


def test_isf_events_do_not_clear_the_import() -> None:
    assert ISF.schema is not None
    for code in ("filed", "accepted"):
        event = ISF.schema.event(code)
        assert event is not None
        assert event.effect is CustomsEffect.AMENDED


# ------------------------------------------------------------------------------------- AC5


def test_declaration_types_keep_their_codes_and_get_schemas() -> None:
    by_code = {d.code: d for d in US.declarations}
    assert by_code["EEI"].schema is customs.EEI
    assert by_code["CBP_3461"].schema is customs.ENTRY
    assert by_code["CBP_7501"].schema is customs.ENTRY_SUMMARY
    assert by_code["ISF"].schema is customs.ISF
    assert by_code["EEI"].direction is TradeDirection.EXPORT
    assert {by_code[c].direction for c in ("CBP_3461", "CBP_7501", "ISF")} == {
        TradeDirection.IMPORT
    }


# The US facts on the branch base (dev + #183) and their statuses, and the SHA-256 of the repr
# of the facts module's constants there (stable across hash seeds). Editing any of them changes
# it; refresh only with a reviewed change to those facts.
_BASE_FACT_STATUSES = {
    ("TaxTreatment", "DESTINATION_CONTROL_STATEMENT"): FactStatus.VERIFIED,
    ("RetentionRule", "CUSTOMS_ENTRY_RECORDS"): FactStatus.VERIFIED,
    ("RetentionRule", "DRAWBACK_RECORDS"): FactStatus.VERIFIED,
    ("RetentionRule", "EXPORT_RECORDS"): FactStatus.VERIFIED,
    ("RetentionRule", "EXPORT_CONTROL_RECORDS"): FactStatus.VERIFIED,
    ("CustomsValueRule", "FOB"): FactStatus.VERIFIED,
    ("AdvanceFiling", "ISF"): FactStatus.VERIFIED,
    ("AdvanceFiling", "EEI"): FactStatus.VERIFIED,
    ("AdvanceFiling", "FDA_PRIOR_NOTICE"): FactStatus.VERIFIED,
    ("PackCalendar", "US"): FactStatus.TO_VERIFY,
    ("ResidencyRule", "DATA_TRANSFERS"): FactStatus.TO_VERIFY,
    ("DocumentLanguageRule", "CI"): FactStatus.TO_VERIFY,
    ("DocumentLanguageRule", "CUSTOMS_DEC"): FactStatus.TO_VERIFY,
}
_BASE_CONSTANTS = (
    "TAX_TREATMENTS", "RETENTION", "CUSTOMS_VALUE_RULES", "ADVANCE_FILINGS", "CALENDAR",
    "RESIDENCY", "DE_MINIMIS_PARAMETERS", "DOCUMENT_LANGUAGES", "NOTES",
)  # fmt: skip
_BASE_DIGEST = "a2c45218d68008ea9e947df7e0606514a68940442ed289a47a24d7d932d47f64"


def _fact_key(fact: Any) -> tuple[str, str]:
    kind = type(fact).__name__
    key = getattr(fact, "code", None) or getattr(fact, "document", None)
    if key is None:
        key = getattr(fact, "basis", None) or getattr(fact, "holiday_country", None)
    return kind, str(key)


def test_ac5_existing_facts_unchanged() -> None:
    existing = repr(tuple(getattr(facts, name) for name in _BASE_CONSTANTS))
    assert hashlib.sha256(existing.encode()).hexdigest() == _BASE_DIGEST
    statuses = {_fact_key(f): f.status for f in US.facts()}
    for key, status in _BASE_FACT_STATUSES.items():
        assert statuses.get(key) is status, key
    assert US.advance_filings is facts.ADVANCE_FILINGS
    assert US.calendar is facts.CALENDAR
    # The base parameters are still there (de minimis from #183, drawback).
    keys = {p.key for p in US.parameters}
    assert {"section_321_de_minimis_suspended", "section_321_de_minimis_repealed"} <= keys
    assert pack_contents.problems(US) == []
    # The register covers every note added (`make verify-report-check`).
    _, result, report = vr.build(vr.ROOT)
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == report


def test_schema_data_is_to_verify_with_sources() -> None:
    assert customs.PROVENANCE
    for name, provenance in customs.PROVENANCE.items():
        assert provenance.status is FactStatus.TO_VERIFY, name
        assert provenance.verify, name
        assert all(re.search(r"read \d{4}-\d{2}-\d{2}", s) for s in provenance.sources), name
        assert any(s.startswith("https://") for s in provenance.sources), name


def test_register_lists_the_customs_items() -> None:
    register = vr.load_register(vr.ROOT / vr.REGISTER)
    ids = {item.id for item in register.items}
    assert {
        "US-EEI-ITN", "US-EEI-LOW-VALUE", "US-EEI-EXEMPTION-LEGENDS", "US-EEI-LICENSED-LINES",
        "US-EEI-LICENCE-CODES", "US-PORT-CODES", "US-ENTRY-NUMBER", "US-ENTRY-TYPES",
        "US-IMPORTER-NUMBER-CBP-ASSIGNED", "US-ENTRY-SUMMARY-DEADLINE", "US-ISF-ELEMENTS",
    } <= ids  # fmt: skip


def test_no_agent_in_us_customs_text() -> None:
    texts: list[str] = []
    for dtype in US.declarations:
        assert dtype.schema is not None
        s = dtype.schema
        texts += [dtype.name, s.number_label, s.number_hint, s.office_label, s.office_hint]
        texts += [*s.notes, *(e.name for e in s.events)]
        for spec in (*s.fields, *s.line_fields):
            texts += [spec.label, spec.hint, *(label for _, label in spec.choices)]
    texts += [customs.ENTRY_SUMMARY_DEADLINE.rule]
    assert texts
    assert not [t for t in texts if "agent" in t.lower()]
