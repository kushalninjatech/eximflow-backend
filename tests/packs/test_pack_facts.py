"""Pack framework v2 contents (ADR 0230): every pack's facts pass the contents check, the Deep
packs state what G1 promised, and the check itself catches each kind of mistake."""

from __future__ import annotations

import dataclasses
import re
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import CountryPack
from app.packs.facts import (
    CUSTOMS_VALUE,
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    FactStatus,
    FilingDeadline,
    HolidaySource,
    ImportLevy,
    NumberingRule,
    PackCalendar,
    Provenance,
    Residency,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TransportMode,
    TreatmentKind,
    ValueBasis,
    Weekday,
    to_verify,
    verified,
)
from app.packs.registry import get_pack, list_packs
from tests.packs.pack_baseline import full_content
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

SPECIALISED = [get_pack(code) for code in ("DE", "FR", "NL", "IT", "GR", "XI")]
ALL = [*list_packs(), *SPECIALISED]
IDS = [p.code + (f"-{p.member_state}" if p.member_state else "") for p in ALL]
SOURCE = verified("https://example.gov/rule")


@pytest.mark.parametrize("pack", ALL, ids=IDS)
def test_every_pack_passes_the_contents_check(pack: CountryPack) -> None:
    assert problems(pack) == []


@pytest.mark.parametrize("pack", ALL, ids=IDS)
def test_every_fact_has_a_source_and_a_status(pack: CountryPack) -> None:
    for fact in pack.facts():
        assert fact.provenance.sources
        assert fact.status in (FactStatus.VERIFIED, FactStatus.TO_VERIFY)


# ---------------------------------------------------------------------------------------------
# What the Deep packs state (G1 acceptance: IN, EU and US)


@pytest.mark.parametrize("code", ["IN", "EU", "US"])
def test_deep_packs_state_the_g1_fields(code: str) -> None:
    pack = get_pack(code)
    assert pack.tax_treatments
    assert pack.retention
    assert pack.customs_value
    assert pack.advance_filings
    assert pack.calendar
    assert pack.residency is not None
    assert pack.residency.rules


def test_india_rule_46_legends_are_verbatim() -> None:
    pack = get_pack("IN")
    lut = pack.tax_treatment("export_lut")
    assert lut is not None
    assert lut.legend == (
        "SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS "
        "UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX"
    )
    assert (lut.legend_required, lut.legend_verbatim, lut.status) == (True, True, "verified")
    assert lut.required_registrations == ("LUT",)
    assert lut.invoice_fields == (
        "recipient_name_and_address",
        "delivery_address",
        "destination_country",
    )
    assert lut.e_invoice == "IRN"
    assert lut.evidence is not None
    assert lut.evidence.status is FactStatus.TO_VERIFY
    paid = pack.tax_treatment("EXPORT_IGST_PAID")
    assert paid is not None
    assert paid.effect is TaxEffect.TAXED
    assert paid.legend is not None
    assert paid.legend.endswith("ON PAYMENT OF INTEGRATED TAX")


def test_india_irn_threshold_and_import_levies() -> None:
    pack = get_pack("IN")
    irn = pack.e_invoice_scheme("IRN")
    assert irn is not None
    assert irn.covers_exports
    in_force = [p for p in irn.phases if p.starts <= date(2023, 8, 1)][-1]
    assert in_force.starts == date(2023, 8, 1)
    assert (in_force.threshold, in_force.currency) == (50_000_000, "INR")
    value = pack.customs_value_on(date(2026, 12, 2))
    assert value is not None
    assert value.basis is ValueBasis.CIF
    assert [(lv.code, lv.base, lv.rate) for lv in value.levies] == [
        ("BCD", (CUSTOMS_VALUE,), None),
        ("SWS", ("BCD",), 10),
        ("IGST", (CUSTOMS_VALUE, "BCD", "SWS"), None),
    ]
    gst = next(r for r in pack.retention if r.code == "GST_RECORDS")
    assert (gst.years, gst.start) == (6, StartEvent.ANNUAL_RETURN_DUE)


def test_india_bill_of_entry_deadline_by_mode() -> None:
    filing = next(f for f in get_pack("IN").advance_filings if f.code == "BILL_OF_ENTRY")
    offsets = {(d.mode, d.variant): d.end_of_day_offset for d in filing.deadlines}
    assert offsets[(TransportMode.SEA, "default")] == -1
    assert offsets[(TransportMode.AIR, "default")] == 0
    neighbours = next(d for d in filing.deadlines if d.variant == "neighbouring_origin")
    assert (neighbours.end_of_day_offset, set(neighbours.origins)) == (
        0,
        {"BD", "MV", "MM", "PK", "LK"},
    )


def test_eu_legends_and_member_state_rows() -> None:
    eu = get_pack("EU")
    reverse = eu.tax_treatment("REVERSE_CHARGE")
    assert reverse is not None
    assert (reverse.legend, reverse.legend_verbatim, reverse.buyer_ids) == (
        "Reverse charge",
        True,
        ("VAT",),
    )
    export = eu.tax_treatment("EXPORT_EXEMPT")
    assert export is not None
    assert export.legend is not None
    assert "Article 146(1)(a) Directive 2006/112/EC" in export.legend
    assert not export.legend_verbatim  # our wording citing the provision (art. 226(11))
    assert export.status is FactStatus.TO_VERIFY
    intra = eu.tax_treatment("INTRA_EU_SUPPLY")
    assert intra is not None
    assert (intra.destinations, intra.buyer_registered) == ((Destination.UNION,), True)
    # At least these member states; EU tickets add more (#218: IT).
    assert {r.member_state for r in eu.retention} >= {None, "DE", "FR", "NL"}


def test_member_states_get_union_wide_rows_and_their_own() -> None:
    de = get_pack("DE")
    assert {(r.code, r.member_state) for r in de.retention} == {
        ("CUSTOMS_DOCUMENTS", None),
        ("BOOKS_AND_CUSTOMS_DOCUMENTS", "DE"),
        ("ACCOUNTING_VOUCHERS", "DE"),
        ("COMMERCIAL_LETTERS", "DE"),
    }
    customs = max(
        (r for r in de.retention if "CUSTOMS_DEC" in r.document_types), key=lambda r: r.years
    )
    assert (customs.years, customs.start) == (10, StartEvent.END_OF_CALENDAR_YEAR)
    assert de.residency is not None
    assert {r.code for r in de.residency.rules} == {"GDPR_TRANSFERS", "BOOKS_LOCATION"}
    it = get_pack("IT")
    assert "CUSTOMS_DOCUMENTS" in {r.code for r in it.retention}
    assert it.residency is not None
    assert {r.code for r in it.residency.rules} == {"GDPR_TRANSFERS"}
    assert {s.code for s in get_pack("FR").e_invoice} >= {"VIDA_DRR", "E_INVOICING_REPORTING"}
    assert "VIDA_DRR" in [s.code for s in it.e_invoice]  # #211 adds IT's SDI


@pytest.mark.parametrize(
    ("code", "country", "subdivision"),
    [("DE", "DE", None), ("GR", "GR", None), ("XI", "GB", "GB-NIR"), ("EU", None, None)],
)
def test_eu_holidays_follow_the_member_state(
    code: str, country: str | None, subdivision: str | None
) -> None:
    calendar = get_pack(code).calendar_on(date(2026, 12, 2))
    assert calendar is not None
    assert (calendar.holiday_country, calendar.holiday_subdivision) == (country, subdivision)
    assert calendar.weekend == (Weekday.SAT, Weekday.SUN)


def test_us_destination_control_statement_is_verbatim() -> None:
    dcs = get_pack("US").tax_treatment("DESTINATION_CONTROL_STATEMENT")
    assert dcs is not None
    assert (dcs.kind, dcs.effect, dcs.legend_verbatim) == (
        TreatmentKind.EXPORT_CONTROL,
        None,
        True,
    )
    assert dcs.legend is not None
    assert dcs.legend.startswith(
        "These items are controlled by the U.S. Government and authorized for export only to "
        "the country of ultimate destination"
    )
    assert dcs.legend.endswith("as otherwise authorized by U.S. law and regulations.")


def test_us_filings_value_and_retention() -> None:
    us = get_pack("US")
    filings = {f.code: f for f in us.advance_filings}
    isf = filings["ISF"].deadlines[0]
    assert (isf.mode, isf.event, isf.hours_before) == (
        TransportMode.SEA,
        DeadlineEvent.LOADING,
        24,
    )
    eei = {d.mode: d.hours_before for d in filings["EEI"].deadlines}
    assert eei[TransportMode.SEA] == 24
    assert eei[TransportMode.AIR] == 2
    assert eei[TransportMode.ROAD] == 1
    assert filings["EEI"].direction is TradeDirection.EXPORT
    value = us.customs_value_on(date(2026, 12, 2))
    assert value is not None
    assert value.basis is ValueBasis.FOB
    entry = next(r for r in us.retention if r.code == "CUSTOMS_ENTRY_RECORDS")
    assert (entry.years, entry.start, entry.direction) == (
        5,
        StartEvent.IMPORT_ENTRY,
        TradeDirection.IMPORT,
    )


def test_standard_packs_carry_only_verified_legal_facts_except_flagged_starts() -> None:
    """Standard packs load verified facts; a row is `to_verify` only where its start event (or
    edition) wasn't stated, and it says so.

    A pack leaves this list when its Deep tickets start: TICKET_STANDARD §10 makes every new fact
    `to_verify` until an expert signs it off (AE, CA, MX, ZA left on 2026-12-04, EG on 2026-12-05,
    BD on 2026-12-11, VN on 2026-12-11 (#189), JP on 2026-12-11 (#117), KR on 2026-12-11 (#135),
    TH on 2026-12-11 (#174); GB, BR, TR, SA were never on it)."""
    for code in ("CN", "ID", "KE", "NG", "MA"):  # fmt: skip


    BD on 2026-12-11, VN on 2026-12-11 (#189), JP on 2026-12-11 (#117), KR on 2026-12-11 (#135); GB,
    BR, TR, SA were never on it)."""
    for code in ("CN", "TH", "ID", "KE", "NG", "MA"):  # fmt: skip
        for fact in get_pack(code).facts():
            if fact.status is FactStatus.TO_VERIFY:
                assert isinstance(fact, RetentionRule), (code, fact)
                assert fact.provenance.verify is not None
                assert "start" in fact.provenance.verify


def test_every_pack_but_global_suggests_a_cell() -> None:
    """Today's packs and every Deep pack suggest a cell; a pack below Deep may not have one yet."""
    for pack in list_packs():
        if pack.code == "_global":
            assert pack.residency is None
        elif full_content(pack):
            assert pack.residency is not None, pack.code
            assert pack.residency.suggested_cells, pack.code
        elif pack.residency is not None:
            assert pack.residency.suggested_cells, pack.code


def test_known_document_types_cover_the_trade_record_types() -> None:
    from app.packs.base import TRADE_RECORD_TYPES

    assert TRADE_RECORD_TYPES <= KNOWN_DOCUMENT_TYPES


# ---------------------------------------------------------------------------------------------
# The check catches each kind of mistake (so content agents can trust a green run)


def bare() -> CountryPack:
    return get_pack("_global")


def treatment(**overrides: object) -> TaxTreatment:
    values: dict[str, object] = {
        "code": "EXPORT",
        "name": "Export",
        "applies_when": "Goods leave",
        "legal_basis": "Act s.1",
        "destinations": (Destination.ABROAD,),
        "effect": TaxEffect.ZERO_RATED,
        "provenance": SOURCE,
    }
    values.update(overrides)
    return TaxTreatment(**values)  # type: ignore[arg-type]


def retention(**overrides: object) -> RetentionRule:
    values: dict[str, object] = {
        "code": "BOOKS",
        "name": "Books",
        "years": 5,
        "start": StartEvent.ISSUE,
        "legal_basis": "Act s.2",
        "provenance": SOURCE,
    }
    values.update(overrides)
    return RetentionRule(**values)  # type: ignore[arg-type]


def test_check_finds_duplicate_codes() -> None:
    pack = dataclasses.replace(bare(), tax_treatments=(treatment(), treatment()))
    assert problems(pack) == ["_global tax_treatment EXPORT: two rows apply on the same day"]


def test_check_finds_overlapping_windows_and_accepts_adjacent_ones() -> None:
    old = retention(effective_to=date(2025, 6, 30))
    new = retention(effective_from=date(2025, 7, 1))
    assert problems(dataclasses.replace(bare(), retention=(old, new))) == []
    clash = retention(effective_from=date(2025, 6, 30))
    assert problems(dataclasses.replace(bare(), retention=(old, clash))) == [
        "_global retention BOOKS: two rows apply on the same day"
    ]


def test_check_finds_two_undated_calendars() -> None:
    calendar = PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="IN",
        provenance=SOURCE,
    )
    pack = dataclasses.replace(get_pack("IN"), calendar=(calendar, calendar))
    assert "IN calendar : two rows apply on the same day" in problems(pack)


def test_check_finds_broken_references() -> None:
    bad = treatment(
        required_registrations=("NOPE",), buyer_ids=("VAT",), e_invoice="MISSING_SCHEME"
    )
    found = problems(dataclasses.replace(bare(), tax_treatments=(bad,)))
    assert found == [
        "_global treatment EXPORT: unknown registration NOPE",
        "_global treatment EXPORT: unknown buyer id VAT",
        "_global treatment EXPORT: unknown e-invoice scheme MISSING_SCHEME",
    ]


def test_check_finds_unknown_document_types_and_copy_problems() -> None:
    bad = retention(document_types=("CI", "NOT_A_DOC"), notes=("Ask your agent",))
    found = problems(dataclasses.replace(bare(), retention=(bad,)))
    assert "_global: unknown document type NOT_A_DOC" in found
    assert any("copy says 'agent'" in p for p in found)


def test_check_finds_member_state_rows_outside_the_eu_pack() -> None:
    found = problems(dataclasses.replace(get_pack("US"), retention=(retention(member_state="DE"),)))
    assert found == ["US RetentionRule BOOKS: member_state DE outside the EU pack"]


def test_check_finds_a_calendar_for_another_country() -> None:
    other = PackCalendar(
        weekend=(Weekday.FRI, Weekday.SAT),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="SA",
        provenance=SOURCE,
    )
    found = problems(dataclasses.replace(get_pack("US"), calendar=(other,)))
    assert found == ["US calendar: holidays of SA, not US"]


def test_check_finds_rules_bypassed_after_construction() -> None:
    """Facts refuse bad values when built; the check still catches one forced in afterwards."""
    t = treatment(legend="Text", legend_required=True)
    object.__setattr__(t, "legend", None)
    r = retention()
    object.__setattr__(r, "years", 0)
    p = Provenance(("https://example.gov",), FactStatus.VERIFIED)
    object.__setattr__(p, "sources", ("not-a-url",))
    v = retention(code="OTHER", provenance=p)
    found = problems(dataclasses.replace(bare(), tax_treatments=(t,), retention=(r, v)))
    assert "_global treatment EXPORT: requires a legend but has none" in found
    assert "_global retention BOOKS: years must be positive" in found
    assert "_global RetentionRule OTHER: verified without a primary-source URL" in found


def test_check_accepts_a_full_synthetic_pack() -> None:
    """Every field populated, as a content agent would (shapes the check must accept)."""
    scheme = EInvoiceScheme(
        code="SCHEME",
        name="E-invoice",
        issued_through="A portal",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        reference_label="Reference",
        reference_pattern=re.compile(r"[A-Z0-9]{10}"),
        phases=(EInvoicePhase(starts=date(2026, 1, 1), scope="Everyone", threshold=None),),
        provenance=to_verify("Act s.3", what="Read the decree"),
    )
    pack = dataclasses.replace(
        get_pack("IN"),
        tax_treatments=(
            treatment(
                e_invoice="SCHEME",
                required_registrations=("LUT",),
                buyer_ids=("GSTIN",),
                evidence=EvidenceRule(documents=("CUSTOMS_DEC", "BL"), provenance=SOURCE),
            ),
        ),
        e_invoice=(scheme,),
        retention=(retention(document_types=("CI",)),),
        customs_value=(
            CustomsValueRule(
                basis=ValueBasis.CIF,
                description="CIF",
                legal_basis="Act s.4",
                levies=(
                    ImportLevy(code="DUTY", name="Duty", base=(CUSTOMS_VALUE,), provenance=SOURCE),
                ),
                provenance=SOURCE,
            ),
        ),
        advance_filings=(
            AdvanceFiling(
                code="MANIFEST",
                name="Manifest",
                direction=TradeDirection.IMPORT,
                deadlines=(
                    FilingDeadline(
                        mode=TransportMode.SEA,
                        event=DeadlineEvent.LOADING,
                        hours_before=24,
                        rule="24 hours before loading",
                    ),
                ),
                provenance=SOURCE,
            ),
        ),
        residency=Residency(suggested_cells=("in-1",)),
        numbering=(
            NumberingRule(document="CI", rule="Up to 16", max_length=16, provenance=SOURCE),
        ),
    )
    assert problems(pack) == []
