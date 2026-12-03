"""AC6: which tax treatments apply to an invoice and which is the default, over synthetic packs
(direction, destination, buyer registration, effective dates, export-control legends), plus the
real IN and EU packs' defaults and the e-invoice reference checks (ADR 0281)."""

from __future__ import annotations

import dataclasses
import re
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.base import CountryPack
from app.packs.facts import (
    DayCount,
    Deadline,
    Destination,
    EInvoiceScheme,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TreatmentKind,
    to_verify,
    verified,
)
from app.packs.registry import get_pack
from app.services.invoice_tax.selection import (
    MAX_REFERENCE,
    EInvoiceProblem,
    WhyNot,
    buyer_registered_for,
    default_treatment,
    destination,
    e_invoice_problem,
    known_treatment,
    select,
    tax_treatments_in_force,
    why_not,
)
from app.services.invoice_tax.service import option_read

SRC = verified("https://example.test/synthetic-statute")
ON = date(2026, 12, 1)
EXPORT = TradeDirection.EXPORT
IMPORT = TradeDirection.IMPORT


def treatment(code: str, *dests: Destination, **kw: object) -> TaxTreatment:
    fields: dict[str, object] = {
        "code": code,
        "name": code.title(),
        "applies_when": "Synthetic condition",
        "legal_basis": "Synthetic Act s.1",
        "destinations": dests,
        "effect": TaxEffect.ZERO_RATED,
        "provenance": SRC,
        **kw,
    }
    if fields.get("kind") is TreatmentKind.EXPORT_CONTROL:
        fields["effect"] = None
    return TaxTreatment(**fields)  # type: ignore[arg-type]


def pack(*treatments: TaxTreatment, schemes: tuple[EInvoiceScheme, ...] = ()) -> CountryPack:
    return dataclasses.replace(
        get_pack("_global"), code="ZZ", tax_treatments=treatments, e_invoice=schemes
    )


EXPORT_ZERO = treatment("EXPORT_ZERO", Destination.ABROAD, Destination.SPECIAL_ZONE)
EXPORT_TAXED = treatment("EXPORT_TAXED", Destination.ABROAD, effect=TaxEffect.TAXED)
DOMESTIC = treatment("DOMESTIC_STD", Destination.DOMESTIC, effect=TaxEffect.TAXED)
UNION_B2B = treatment("UNION_B2B", Destination.UNION, buyer_registered=True, buyer_ids=("VAT",))
UNION_B2C = treatment(
    "UNION_B2C",
    Destination.UNION,
    effect=TaxEffect.TAXED,
    buyer_registered=False,
    buyer_ids=("VAT",),
)
IMPORT_RC = treatment(
    "IMPORT_RC", Destination.DOMESTIC, direction=IMPORT, effect=TaxEffect.REVERSE_CHARGE
)
LEGEND = treatment("DCS", Destination.ABROAD, kind=TreatmentKind.EXPORT_CONTROL)
SYNTHETIC = pack(LEGEND, DOMESTIC, UNION_B2B, UNION_B2C, EXPORT_ZERO, EXPORT_TAXED, IMPORT_RC)


# ---------------------------------------------------------------- destination


@pytest.mark.parametrize(
    ("seller", "buyer", "expected"),
    [
        ("IN", "IN", Destination.DOMESTIC),
        ("in", " IN ", Destination.DOMESTIC),
        ("IN", "DE", Destination.ABROAD),
        ("DE", "FR", Destination.UNION),
        ("DE", "DE", Destination.DOMESTIC),
        ("DE", "US", Destination.ABROAD),
        ("US", "DE", Destination.ABROAD),
        ("DE", "GB", Destination.ABROAD),
        ("DE", None, Destination.ABROAD),
        (None, "DE", Destination.ABROAD),
    ],
)
def test_ac6_destination(seller: str | None, buyer: str | None, expected: Destination) -> None:
    assert destination(seller, buyer) is expected


def test_ac6_destination_never_infers_a_special_zone() -> None:
    results = {destination(s, b) for s in ("IN", "DE", "AE") for b in ("IN", "DE", "AE", "FR")}
    assert Destination.SPECIAL_ZONE not in results


def test_ac6_destination_union_is_the_given_membership() -> None:
    assert destination("AA", "BB", union={"AA", "BB"}) is Destination.UNION
    assert destination("AA", "CC", union={"AA", "BB"}) is Destination.ABROAD


# ---------------------------------------------------------------- filters


@pytest.mark.parametrize(
    ("direction", "codes"),
    [
        (EXPORT, ["DOMESTIC_STD", "UNION_B2B", "UNION_B2C", "EXPORT_ZERO", "EXPORT_TAXED"]),
        (IMPORT, ["IMPORT_RC"]),
    ],
)
def test_ac6_direction_filter_and_export_control_excluded(
    direction: TradeDirection, codes: list[str]
) -> None:
    assert [t.code for t in tax_treatments_in_force(SYNTHETIC, direction, ON)] == codes


@pytest.mark.parametrize(
    ("dest", "ids", "default"),
    [
        (Destination.ABROAD, (), "EXPORT_ZERO"),
        (Destination.DOMESTIC, (), "DOMESTIC_STD"),
        (Destination.UNION, ("VAT",), "UNION_B2B"),
        (Destination.UNION, (), "UNION_B2C"),
        (Destination.UNION, ("EORI",), "UNION_B2C"),
        (Destination.SPECIAL_ZONE, (), "EXPORT_ZERO"),
    ],
)
def test_ac6_default_by_destination_and_buyer_registration(
    dest: Destination, ids: tuple[str, ...], default: str
) -> None:
    chosen = default_treatment(SYNTHETIC, direction=EXPORT, on=ON, dest=dest, buyer_id_types=ids)
    assert chosen is not None
    assert chosen.code == default


@pytest.mark.parametrize(
    ("required", "ids", "reason"),
    [
        (None, (), None),
        (None, ("VAT",), None),
        (True, ("VAT",), None),
        (True, (), WhyNot.BUYER_REGISTRATION),
        (False, (), None),
        (False, ("VAT",), WhyNot.BUYER_REGISTRATION),
    ],
)
def test_ac6_buyer_registered_none_true_false(
    required: bool | None, ids: tuple[str, ...], reason: WhyNot | None
) -> None:
    t = treatment("T", Destination.UNION, buyer_registered=required, buyer_ids=("VAT",))
    assert why_not(t, Destination.UNION, frozenset(ids)) is reason


def test_ac6_destination_is_checked_before_registration() -> None:
    assert why_not(UNION_B2B, Destination.ABROAD, frozenset()) is WhyNot.DESTINATION


def test_ac6_buyer_registered_needs_a_listed_id_type() -> None:
    assert buyer_registered_for(UNION_B2B, {"VAT"})
    assert not buyer_registered_for(UNION_B2B, {"EORI"})
    assert not buyer_registered_for(EXPORT_ZERO, {"VAT"})


@pytest.mark.parametrize(
    ("on", "codes"),
    [
        (date(2025, 12, 31), ["OLD"]),
        (date(2026, 1, 1), ["NEW"]),
        (date(2026, 6, 30), ["NEW"]),
        (date(2026, 7, 1), []),
    ],
)
def test_ac6_effective_dates(on: date, codes: list[str]) -> None:
    dated = pack(
        treatment("OLD", Destination.ABROAD, effective_to=date(2025, 12, 31)),
        treatment(
            "NEW",
            Destination.ABROAD,
            effective_from=date(2026, 1, 1),
            effective_to=date(2026, 6, 30),
        ),
    )
    selection = select(dated, direction=EXPORT, on=on, dest=Destination.ABROAD)
    assert [o.treatment.code for o in selection.options] == codes
    assert selection.default_code == (codes[0] if codes else None)
    assert selection.treatment_required is bool(codes)
    assert selection.pack_states_treatments


def test_ac6_export_control_never_the_default() -> None:
    only_legend = pack(LEGEND)
    selection = select(only_legend, direction=EXPORT, on=ON, dest=Destination.ABROAD)
    assert selection.options == ()
    assert selection.default is None
    assert not selection.pack_states_treatments
    assert not selection.treatment_required


def test_ac6_options_mark_why_the_others_do_not_apply() -> None:
    selection = select(
        SYNTHETIC, direction=EXPORT, on=ON, dest=Destination.UNION, buyer_id_types=["vat"]
    )
    assert selection.buyer_registered
    assert [(o.treatment.code, o.why_not) for o in selection.options] == [
        ("DOMESTIC_STD", WhyNot.DESTINATION),
        ("UNION_B2B", None),
        ("UNION_B2C", WhyNot.BUYER_REGISTRATION),
        ("EXPORT_ZERO", WhyNot.DESTINATION),
        ("EXPORT_TAXED", WhyNot.DESTINATION),
    ]
    assert selection.default_code == "UNION_B2B"


def test_ac6_no_candidate_means_no_default() -> None:
    exports_only = pack(EXPORT_ZERO)
    selection = select(exports_only, direction=EXPORT, on=ON, dest=Destination.DOMESTIC)
    assert selection.default is None
    assert selection.treatment_required  # the person picks
    assert [o.why_not for o in selection.options] == [WhyNot.DESTINATION]


def test_ac3_empty_pack_states_nothing() -> None:
    selection = select(pack(), direction=EXPORT, on=ON, dest=Destination.ABROAD)
    assert (selection.pack_states_treatments, selection.treatment_required) == (False, False)
    assert selection.default_code is None


def test_ac6_known_treatment_is_in_force_for_the_direction() -> None:
    assert known_treatment(SYNTHETIC, " export_zero ", direction=EXPORT, on=ON) is EXPORT_ZERO
    assert known_treatment(SYNTHETIC, "IMPORT_RC", direction=EXPORT, on=ON) is None
    assert known_treatment(SYNTHETIC, "DCS", direction=EXPORT, on=ON) is None
    assert known_treatment(SYNTHETIC, "NOPE", direction=EXPORT, on=ON) is None


# ---------------------------------------------------------------- real packs


def test_ac1_in_pack_defaults_to_export_under_lut() -> None:
    selection = select(get_pack("IN"), direction=EXPORT, on=ON, dest=destination("IN", "DE"))
    assert selection.destination is Destination.ABROAD
    assert selection.default_code == "EXPORT_LUT"
    assert [o.treatment.code for o in selection.options] == ["EXPORT_LUT", "EXPORT_IGST_PAID"]
    assert all(o.applicable for o in selection.options)
    assert not selection.buyer_registered


def test_ac1_in_pack_domestic_sale_has_no_export_default() -> None:
    selection = select(get_pack("IN"), direction=EXPORT, on=ON, dest=destination("IN", "IN"))
    assert selection.default is None
    assert {o.why_not for o in selection.options} == {WhyNot.DESTINATION}


def test_ac2_eu_pack_intra_community_supply_to_a_registered_buyer() -> None:
    selection = select(
        get_pack("DE"),
        direction=EXPORT,
        on=ON,
        dest=destination("DE", "FR"),
        buyer_id_types=["VAT"],
    )
    assert (selection.destination, selection.buyer_registered) == (Destination.UNION, True)
    assert selection.default_code == "INTRA_EU_SUPPLY"


def test_ac2_eu_pack_unregistered_buyer_gets_no_default() -> None:
    selection = select(
        get_pack("DE"), direction=EXPORT, on=ON, dest=destination("DE", "FR"), buyer_id_types=[]
    )
    assert not selection.buyer_registered
    assert selection.default is None


def test_option_read_carries_evidence_period_and_provenance() -> None:
    lut = select(get_pack("IN"), direction=EXPORT, on=ON, dest=Destination.ABROAD).options[0]
    read = option_read(lut)
    assert read.code == "EXPORT_LUT"
    assert read.effect is TaxEffect.ZERO_RATED
    assert read.required_registrations == ["LUT"]
    assert read.e_invoice == "IRN"
    assert read.evidence is not None
    assert (read.evidence.documents, read.evidence.due) == (["CUSTOMS_DEC"], "P3M")
    assert read.status.value == "verified"
    assert (read.applicable, read.why_not) == (True, None)


def test_option_read_days_period_and_to_verify() -> None:
    t = treatment(
        "DAYS",
        Destination.ABROAD,
        evidence=EvidenceRule(
            documents=("BL",),
            deadline=Deadline(start=StartEvent.EXPORT, days=90, rule="Within 90 days"),
            provenance=SRC,
        ),
        provenance=to_verify("Synthetic note", what="Read the statute"),
    )
    [option] = select(pack(t), direction=EXPORT, on=ON, dest=Destination.UNION).options
    read = option_read(option)
    assert read.evidence is not None
    assert (read.evidence.due, read.evidence.rule) == ("P90D", "Within 90 days")
    assert (read.status.value, read.verify) == ("to_verify", "Read the statute")
    assert (read.applicable, read.why_not) == (False, "destination")


@pytest.mark.parametrize(
    ("deadline", "due", "day_count", "end_of_month"),
    [
        (
            Deadline(
                start=StartEvent.EXPORT,
                days=10,
                day_count=DayCount.WORKING,
                rule="Within 10 working days",
            ),
            "P10D",
            DayCount.WORKING,
            False,
        ),
        (
            Deadline(
                start=StartEvent.CUSTOMS_CLEARANCE,
                months=2,
                end_of_month=True,
                rule="By the end of the second month after clearance",
            ),
            "P2M",
            DayCount.CALENDAR,
            True,
        ),
        (None, None, None, False),
    ],
)
def test_option_read_says_working_days_and_end_of_month(
    deadline: Deadline | None, due: str | None, day_count: DayCount | None, end_of_month: bool
) -> None:
    """`due` alone can't say "working days" or "to the end of the month": the flags do."""
    t = treatment(
        "FLAGGED",
        Destination.ABROAD,
        evidence=EvidenceRule(documents=("BL",), deadline=deadline, provenance=SRC),
    )
    [option] = select(pack(t), direction=EXPORT, on=ON, dest=Destination.ABROAD).options
    evidence = option_read(option).evidence
    assert evidence is not None
    assert (evidence.due, evidence.day_count, evidence.end_of_month) == (
        due,
        day_count,
        end_of_month,
    )
    assert evidence.rule == (deadline.rule if deadline is not None else None)


# ---------------------------------------------------------------- e-invoice references


PATTERNED = EInvoiceScheme(
    code="SYNTH_EI",
    name="Synthetic e-invoice",
    issued_through="Synthetic portal",
    destinations=(Destination.ABROAD,),
    reference_label="SEI",
    reference_pattern=re.compile(r"[0-9a-f]{64}"),
    provenance=SRC,
)
FREE = dataclasses.replace(PATTERNED, code="FREE_EI", reference_pattern=None)
LATER = dataclasses.replace(PATTERNED, code="LATER_EI", effective_from=date(2027, 1, 1))
EI_PACK = pack(schemes=(PATTERNED, FREE, LATER))


@pytest.mark.parametrize(
    ("scheme", "reference", "problem"),
    [
        ("SYNTH_EI", "a" * 64, None),
        (" synth_ei ", "a" * 64, None),
        ("SYNTH_EI", "A" * 64, EInvoiceProblem.REFERENCE_INVALID),
        ("SYNTH_EI", "a" * 63, EInvoiceProblem.REFERENCE_INVALID),
        ("FREE_EI", "anything-at-all/42", None),
        ("FREE_EI", "   ", EInvoiceProblem.REFERENCE_INVALID),
        ("FREE_EI", "x" * MAX_REFERENCE, None),
        ("FREE_EI", "x" * (MAX_REFERENCE + 1), EInvoiceProblem.REFERENCE_INVALID),
        ("IRN", "a" * 64, EInvoiceProblem.SCHEME_UNKNOWN),
        ("", "a" * 64, EInvoiceProblem.SCHEME_UNKNOWN),
        ("LATER_EI", "a" * 64, EInvoiceProblem.SCHEME_UNKNOWN),
    ],
)
def test_ac5_e_invoice_reference_checks(
    scheme: str, reference: str, problem: EInvoiceProblem | None
) -> None:
    found, got = e_invoice_problem(EI_PACK, scheme, reference, on=ON)
    assert got is problem
    if problem is not EInvoiceProblem.SCHEME_UNKNOWN:
        assert found is not None


def test_ac5_in_pack_knows_irn() -> None:
    found, problem = e_invoice_problem(get_pack("IN"), "irn", "f" * 64, on=ON)
    assert problem is None
    assert found is not None
    assert found.code == "IRN"
