"""Pack framework v2 facts refuse inconsistent values when built (ADR 0230), and the pack helpers
walk, look up and narrow them."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import TradeDirection
from app.packs.facts import (
    CUSTOMS_VALUE,
    AdvanceFiling,
    CustomsValueRule,
    DayCount,
    Deadline,
    DeadlineEvent,
    Destination,
    DocumentLanguageRule,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    FactStatus,
    FilingDeadline,
    FilingParty,
    HolidaySource,
    ImportLevy,
    NumberingRule,
    PackCalendar,
    Provenance,
    Residency,
    ResidencyRule,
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
from app.packs.registry import get_pack

URL = "https://example.gov/rule"
SOURCE = verified(URL)


# ---------------------------------------------------------------------------------------------
# Provenance


def test_verified_and_to_verify_helpers() -> None:
    assert verified(URL) == Provenance((URL,), FactStatus.VERIFIED)
    flagged = to_verify("Act s.1", URL, what="Read the act")
    assert (flagged.status, flagged.verify, flagged.sources) == (
        FactStatus.TO_VERIFY,
        "Read the act",
        ("Act s.1", URL),
    )


@pytest.mark.parametrize(
    ("sources", "status", "verify", "message"),
    [
        ((), FactStatus.VERIFIED, None, "at least one source"),
        (("",), FactStatus.TO_VERIFY, "x", "non-empty and trimmed"),
        ((" https://a.gov",), FactStatus.VERIFIED, None, "non-empty and trimmed"),
        ((URL, URL), FactStatus.VERIFIED, None, "listed once"),
        (("Act s.1",), FactStatus.VERIFIED, None, "https URL"),
        (("http://insecure.gov",), FactStatus.VERIFIED, None, "https URL"),
        ((URL,), FactStatus.VERIFIED, "still unsure", "nothing left to verify"),
        ((URL,), FactStatus.TO_VERIFY, None, "says what to check"),
        ((URL,), FactStatus.TO_VERIFY, "  ", "says what to check"),
    ],
)
def test_provenance_rules(
    sources: tuple[str, ...], status: FactStatus, verify: str | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        Provenance(sources, status, verify)


# ---------------------------------------------------------------------------------------------
# Windows and member states (every fact)


def rule(**overrides: object) -> RetentionRule:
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


def test_in_force_is_inclusive_and_open_ended() -> None:
    window = rule(effective_from=date(2025, 7, 1), effective_to=date(2026, 6, 30))
    assert not window.in_force(date(2025, 6, 30))
    assert window.in_force(date(2025, 7, 1))
    assert window.in_force(date(2026, 6, 30))
    assert not window.in_force(date(2026, 7, 1))
    assert rule().in_force(date(1900, 1, 1))
    assert rule(effective_from=date(2030, 1, 1)).in_force(date(2099, 1, 1))
    assert window.status is FactStatus.VERIFIED


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"effective_from": date(2026, 1, 2), "effective_to": date(2026, 1, 1)}, "stop applying"),
        ({"member_state": "deu"}, "ISO alpha-2"),
        ({"years": 0}, "1-30 years"),
        ({"years": 31}, "1-30 years"),
        ({"code": "books"}, "UPPER_SNAKE"),
        ({"name": " Books"}, "trimmed"),
        ({"legal_basis": ""}, "trimmed"),
        ({"document_types": ("CI", "CI")}, "listed once"),
        ({"document_types": ("ci",)}, "UPPER_SNAKE"),
    ],
)
def test_retention_rules(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        rule(**overrides)


# ---------------------------------------------------------------------------------------------
# Deadlines


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({}, "days or months, not both"),
        ({"days": 1, "months": 1}, "days or months, not both"),
        ({"days": 0}, "at least one"),
        ({"months": -1}, "at least one"),
        ({"months": 2, "day_count": DayCount.WORKING}, "counted in days"),
        ({"days": 1, "rule": ""}, "trimmed"),
    ],
)
def test_deadline_rules(overrides: dict[str, object], message: str) -> None:
    values: dict[str, object] = {"start": StartEvent.INVOICE_DATE, "rule": "Within the period"}
    values.update(overrides)
    with pytest.raises(ValueError, match=message):
        Deadline(**values)  # type: ignore[arg-type]


def test_deadline_shapes() -> None:
    working = Deadline(
        start=StartEvent.CUSTOMS_CLEARANCE, days=1, day_count=DayCount.WORKING, rule="Next day"
    )
    month_end = Deadline(
        start=StartEvent.CUSTOMS_CLEARANCE, months=2, end_of_month=True, rule="End of month 2"
    )
    assert (working.days, month_end.months, month_end.end_of_month) == (1, 2, True)


# ---------------------------------------------------------------------------------------------
# Tax treatments and evidence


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


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"code": "export"}, "UPPER_SNAKE"),
        ({"destinations": ()}, "names its destinations"),
        ({"destinations": (Destination.ABROAD, Destination.ABROAD)}, "listed once"),
        ({"effect": None}, "tax effect"),
        ({"kind": TreatmentKind.EXPORT_CONTROL}, "tax effect"),
        ({"legend_required": True}, "requires a legend carries it"),
        ({"legend_required": True, "legend": ""}, "trimmed"),
        ({"legend_verbatim": True}, "verbatim legend needs"),
        ({"required_registrations": ("lut",)}, "UPPER_SNAKE"),
        ({"buyer_ids": ("vat",)}, "UPPER_SNAKE"),
        ({"e_invoice": "irn"}, "UPPER_SNAKE"),
        ({"invoice_fields": ("Delivery Address",)}, "lower_snake"),
        ({"invoice_fields": ("a", "a")}, "listed once"),
        ({"applies_when": "Goods leave "}, "trimmed"),
    ],
)
def test_treatment_rules(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        treatment(**overrides)


def test_export_control_legend_has_no_tax_effect() -> None:
    dcs = treatment(
        kind=TreatmentKind.EXPORT_CONTROL, effect=None, legend="Controlled", legend_required=True
    )
    assert dcs.effect is None
    assert dcs.direction is TradeDirection.EXPORT


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"documents": ()}, "names its documents"),
        ({"documents": ("CI", "CI")}, "listed once"),
        ({"consequence": ""}, "trimmed"),
    ],
)
def test_evidence_rules(overrides: dict[str, object], message: str) -> None:
    values: dict[str, object] = {"documents": ("CUSTOMS_DEC",), "provenance": SOURCE}
    values.update(overrides)
    with pytest.raises(ValueError, match=message):
        EvidenceRule(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------
# E-invoicing


def scheme(**overrides: object) -> EInvoiceScheme:
    values: dict[str, object] = {
        "code": "SCHEME",
        "name": "E-invoice",
        "issued_through": "A portal",
        "destinations": (Destination.ABROAD,),
        "provenance": SOURCE,
    }
    values.update(overrides)
    return EInvoiceScheme(**values)  # type: ignore[arg-type]


def test_scheme_coverage_and_start() -> None:
    phased = scheme(
        phases=(
            EInvoicePhase(
                starts=date(2027, 1, 1), scope="Large", threshold=Decimal(5), currency="AED"
            ),
            EInvoicePhase(starts=date(2027, 7, 1), scope="Everyone else"),
        )
    )
    assert phased.covers_exports
    assert phased.required_from == date(2027, 1, 1)
    union_only = scheme(destinations=(Destination.UNION,))
    assert not union_only.covers_exports
    assert union_only.required_from is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"destinations": ()}, "supplies it covers"),
        ({"reference_label": ""}, "trimmed"),
        (
            {
                "phases": (
                    EInvoicePhase(starts=date(2027, 7, 1), scope="b"),
                    EInvoicePhase(starts=date(2027, 1, 1), scope="a"),
                )
            },
            "date order",
        ),
        (
            {
                "phases": (
                    EInvoicePhase(starts=date(2027, 1, 1), scope="a"),
                    EInvoicePhase(starts=date(2027, 1, 1), scope="b"),
                )
            },
            "date order",
        ),
        ({"foreign_supplier_id": "EI00000000030"}, "self-billed imports"),
    ],
)
def test_scheme_rules(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        scheme(**overrides)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"threshold": Decimal(1)}, "comes with its currency"),
        ({"currency": "AED"}, "comes with its currency"),
        ({"threshold": Decimal(0), "currency": "AED"}, "positive"),
        ({"threshold": Decimal(1), "currency": "aed"}, "ISO 4217"),
        ({"scope": ""}, "trimmed"),
    ],
)
def test_phase_rules(kwargs: dict[str, object], message: str) -> None:
    values: dict[str, object] = {"starts": date(2027, 1, 1), "scope": "Everyone"}
    values.update(kwargs)
    with pytest.raises(ValueError, match=message):
        EInvoicePhase(**values)  # type: ignore[arg-type]


def test_self_billed_imports_take_a_supplier_placeholder() -> None:
    s = scheme(self_billed_imports=True, foreign_supplier_id="EI00000000030")
    assert s.foreign_supplier_id == "EI00000000030"


# ---------------------------------------------------------------------------------------------
# Customs value and levies


def levy(code: str, *base: str, rate: str | None = None) -> ImportLevy:
    return ImportLevy(
        code=code,
        name=code.title(),
        base=base,
        rate=Decimal(rate) if rate is not None else None,
        provenance=SOURCE,
    )


def test_levies_build_on_earlier_ones() -> None:
    value = CustomsValueRule(
        basis=ValueBasis.CIF,
        description="CIF",
        legal_basis="Act",
        levies=(levy("DUTY", CUSTOMS_VALUE), levy("VAT", CUSTOMS_VALUE, "DUTY", rate="20")),
        provenance=SOURCE,
    )
    assert [lv.code for lv in value.levies] == ["DUTY", "VAT"]


@pytest.mark.parametrize(
    ("levies", "message"),
    [
        ((levy("VAT", CUSTOMS_VALUE, "DUTY"), levy("DUTY", CUSTOMS_VALUE)), "not listed before"),
        ((levy("DUTY", CUSTOMS_VALUE), levy("DUTY", CUSTOMS_VALUE)), "listed once"),
    ],
)
def test_customs_value_rules(levies: tuple[ImportLevy, ...], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        CustomsValueRule(
            basis=ValueBasis.FOB,
            description="FOB",
            legal_basis="Act",
            levies=levies,
            provenance=SOURCE,
        )


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: levy("DUTY"), "names its base"),
        (lambda: levy("DUTY", "DUTY"), "its own base"),
        (lambda: levy("DUTY", CUSTOMS_VALUE, CUSTOMS_VALUE), "listed once"),
        (lambda: levy("DUTY", CUSTOMS_VALUE, rate="101"), "percentage"),
        (lambda: levy("DUTY", CUSTOMS_VALUE, rate="-1"), "percentage"),
        (lambda: levy("duty", CUSTOMS_VALUE), "UPPER_SNAKE"),
    ],
)
def test_levy_rules(build: Callable[[], ImportLevy], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()


# ---------------------------------------------------------------------------------------------
# Advance filings


def deadline(**overrides: object) -> FilingDeadline:
    values: dict[str, object] = {
        "mode": TransportMode.SEA,
        "event": DeadlineEvent.LOADING,
        "hours_before": 24,
        "rule": "24 hours before loading",
    }
    values.update(overrides)
    return FilingDeadline(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"hours_before": None}, "hours before the event or an end of day"),
        ({"end_of_day_offset": -1}, "hours before the event or an end of day"),
        ({"hours_before": -1}, "0 to 720"),
        ({"hours_before": None, "end_of_day_offset": 1}, "0 to -30"),
        ({"variant": "Short Sea"}, "lower_snake"),
        ({"origins": ("bd",)}, "ISO alpha-2"),
        ({"origins": ("BD", "BD")}, "listed once"),
        ({"condition": ""}, "trimmed"),
    ],
)
def test_filing_deadline_rules(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        deadline(**overrides)


def filing(**overrides: object) -> AdvanceFiling:
    values: dict[str, object] = {
        "code": "MANIFEST",
        "name": "Manifest",
        "direction": TradeDirection.IMPORT,
        "deadlines": (deadline(),),
        "provenance": SOURCE,
    }
    values.update(overrides)
    return AdvanceFiling(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"deadlines": ()}, "at least one deadline"),
        ({"deadlines": (deadline(), deadline(hours_before=4))}, "modes and variants"),
        ({"filed_by": (FilingParty.CARRIER, FilingParty.CARRIER)}, "listed once"),
        ({"system": ""}, "trimmed"),
        ({"code": "manifest"}, "UPPER_SNAKE"),
    ],
)
def test_advance_filing_rules(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        filing(**overrides)


def test_a_mode_can_have_variants() -> None:
    f = filing(deadlines=(deadline(), deadline(variant="bulk", event=DeadlineEvent.ARRIVAL)))
    assert [d.variant for d in f.deadlines] == ["default", "bulk"]


# ---------------------------------------------------------------------------------------------
# Calendar, residency, languages, numbering


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"weekend": ()}, "one to three days"),
        ({"weekend": (Weekday.FRI, Weekday.SAT, Weekday.SUN, Weekday.MON)}, "one to three"),
        ({"weekend": (Weekday.SUN, Weekday.SUN)}, "listed once"),
        ({"holiday_country": "gb"}, "ISO alpha-2"),
        ({"holiday_subdivision": "NIR"}, "ISO 3166-2"),
        ({"holiday_subdivision": "IE-D"}, "within holiday_country"),
    ],
)
def test_calendar_rules(overrides: dict[str, object], message: str) -> None:
    values: dict[str, object] = {
        "weekend": (Weekday.SAT, Weekday.SUN),
        "holiday_source": HolidaySource.PYTHON_HOLIDAYS,
        "holiday_country": "GB",
        "provenance": SOURCE,
    }
    values.update(overrides)
    with pytest.raises(ValueError, match=message):
        PackCalendar(**values)  # type: ignore[arg-type]


def test_residency_rules() -> None:
    assert Residency(suggested_cells=("ca-1", "us-1")).rules == ()
    with pytest.raises(ValueError, match="at least one cell"):
        Residency(suggested_cells=())
    with pytest.raises(ValueError, match="listed once"):
        Residency(suggested_cells=("eu-1", "eu-1"))
    with pytest.raises(ValueError, match="unknown cells"):
        Residency(suggested_cells=("mars-1",))
    with pytest.raises(ValueError, match="trimmed"):
        ResidencyRule(code="RULE", summary="x", legal_basis="y", tenant_duty="", provenance=SOURCE)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"languages": ()}, "ISO 639"),
        ({"languages": ("Arabic",)}, "ISO 639"),
        ({"languages": ("ar", "ar")}, "listed once"),
        ({"conclusive": "en"}, "one of the required"),
        ({"document": "ci"}, "UPPER_SNAKE"),
    ],
)
def test_document_language_rules(overrides: dict[str, object], message: str) -> None:
    values: dict[str, object] = {
        "document": "CI",
        "languages": ("ar",),
        "rule": "Tax invoices in Arabic",
        "provenance": SOURCE,
    }
    values.update(overrides)
    with pytest.raises(ValueError, match=message):
        DocumentLanguageRule(**values)  # type: ignore[arg-type]


def test_numbering_rules() -> None:
    lk = NumberingRule(
        document="CI",
        rule="YYMMM_QQQQ_XXXXX",
        pattern=re.compile(r"\d{2}[A-Z]{3}_[A-Z0-9]{1,15}_\d+"),
        max_length=40,
        example="26JUL_A1_00001",
        provenance=SOURCE,
    )
    assert lk.allows("26JUL_A1_00001")
    assert not lk.allows("26JUL A1 00001")
    assert not lk.allows("26JUL_A1_" + "1" * 40)
    with pytest.raises(ValueError, match="pattern or a maximum length"):
        NumberingRule(document="CI", rule="x", provenance=SOURCE)
    with pytest.raises(ValueError, match="follows the rule"):
        NumberingRule(document="CI", rule="x", max_length=3, example="1234", provenance=SOURCE)
    with pytest.raises(ValueError, match="positive"):
        NumberingRule(document="CI", rule="x", max_length=0, provenance=SOURCE)


# ---------------------------------------------------------------------------------------------
# CountryPack helpers


def test_facts_walks_nested_facts_after_their_parent() -> None:
    pack = get_pack("IN")
    facts = list(pack.facts())
    lut = pack.tax_treatment("EXPORT_LUT")
    assert lut is not None
    assert lut.evidence is not None
    assert facts[facts.index(lut) + 1] is lut.evidence
    value = pack.customs_value[0]
    assert facts[facts.index(value) + 1 : facts.index(value) + 4] == list(value.levies)
    assert len(facts) == len({id(f) for f in facts})


def test_lookups_respect_windows() -> None:
    old = treatment(effective_to=date(2025, 6, 30), name="Old")
    new = treatment(effective_from=date(2025, 7, 1), name="New")
    pack = dataclasses.replace(get_pack("_global"), tax_treatments=(old, new))
    assert pack.tax_treatment(" export ") is old  # without a date: the first row
    found = pack.tax_treatment("EXPORT", on=date(2026, 1, 1))
    assert found is not None
    assert found.name == "New"
    assert pack.tax_treatment("EXPORT", on=date(2025, 1, 1)) is old
    assert pack.tax_treatment("OTHER") is None
    assert pack.e_invoice_scheme("NONE") is None
    assert pack.calendar_on(date(2026, 1, 1)) is None
    assert pack.customs_value_on(date(2026, 1, 1)) is None


def test_scheme_lookup_respects_windows() -> None:
    later = scheme(effective_from=date(2030, 1, 1))
    pack = dataclasses.replace(get_pack("_global"), e_invoice=(later,))
    assert pack.e_invoice_scheme("scheme") is later
    assert pack.e_invoice_scheme("SCHEME", on=date(2026, 1, 1)) is None


def test_narrowed_to_keeps_union_wide_and_own_rows() -> None:
    eu = get_pack("EU")
    levied = dataclasses.replace(
        eu.customs_value[0],
        levies=(
            dataclasses.replace(levy("DUTY", CUSTOMS_VALUE)),
            dataclasses.replace(levy("VAT_DE", CUSTOMS_VALUE), member_state="DE"),
        ),
    )
    pack = dataclasses.replace(eu, customs_value=(levied,))
    assert [lv.code for lv in pack.narrowed_to("DE").customs_value[0].levies] == ["DUTY", "VAT_DE"]
    assert [lv.code for lv in pack.narrowed_to("FR").customs_value[0].levies] == ["DUTY"]
    fr = eu.narrowed_to("FR")
    assert {r.member_state for r in fr.retention} == {None, "FR"}
    assert fr.residency is not None
    assert [r.code for r in fr.residency.rules] == ["GDPR_TRANSFERS"]
    assert dataclasses.replace(eu, residency=None).narrowed_to("DE").residency is None


def test_keyed_facts_are_unique_and_carry_member_state_and_window() -> None:
    from app.packs.registry import list_packs

    for pack in list_packs():
        keys = [k for k, _ in pack.keyed_facts()]
        assert len(keys) == len(set(keys)), pack.code
        assert [f for _, f in pack.keyed_facts()] == list(pack.facts())
    eu = dict(get_pack("EU").keyed_facts())
    assert "retention:BUSINESS_RECORDS:NL" in eu
    assert "retention:CUSTOMS_DOCUMENTS" in eu
    vn = dict(get_pack("VN").keyed_facts())
    assert "tax_treatment:EXPORT_ZERO_RATED:2025-07-01.." in vn
    assert "tax_treatment:EXPORT_ZERO_RATED:2025-07-01..:evidence:2025-07-01.." in vn
    india = dict(get_pack("IN").keyed_facts())
    assert {"customs_value:levy:BCD", "customs_value:levy:SWS", "calendar", "numbering:CI"} <= set(
        india
    )
