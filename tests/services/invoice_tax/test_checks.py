"""The finalise checks, pure (ADR 0281 amendment, #60): treatment present, seller registrations
live on the issue date, buyer ids accepted by the buyer's own pack, `to_verify` rules flagged, and
the snapshot. The e-invoice reference never refuses finalise: the snapshot states it as required
when the entity is in scope, and its own check is kept for the later send gate. Synthetic
treatments plus the real IN and EU treatments; all data is synthetic."""

from __future__ import annotations

import dataclasses
from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.facts import (
    Destination,
    EInvoiceScheme,
    FactStatus,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)
from app.packs.registry import get_pack
from app.services.invoice_tax.checks import (
    PROBLEM_CODE,
    CheckOutcome,
    HeldRegistration,
    InvoiceTaxFacts,
    ProblemKind,
    buyer_id_problem,
    e_invoice_reference_problem,
    e_invoice_requirement,
    problems,
    registration_problem,
    snapshot,
    treatment_required,
    unmet,
)
from app.services.invoice_tax.selection import Selection, known_treatment, select

ON = date(2026, 12, 1)
SRC = verified("https://example.test/synthetic-statute")
TO_VERIFY = to_verify("Synthetic Act s.9", what="Confirm the synthetic registration rule.")
# Synthetic, check-digit valid French VAT numbers; the same SIREN with a wrong key fails.
FR_VAT = "FR40303265045"
FR_VAT_ALT = "FR11123456782"
FR_VAT_BAD_KEY = "FR99123456782"
VERIFIED = {"fact_status": "verified", "verify": None}


def treatment(code: str = "SYN_EXPORT", **kw: object) -> TaxTreatment:
    fields: dict[str, object] = {
        "code": code,
        "name": "Synthetic export",
        "applies_when": "Synthetic condition",
        "legal_basis": "Synthetic Act s.1",
        "destinations": (Destination.ABROAD, Destination.UNION),
        "effect": TaxEffect.ZERO_RATED,
        "provenance": SRC,
        **kw,
    }
    return TaxTreatment(**fields)  # type: ignore[arg-type]


LUT_LIKE = treatment(required_registrations=("LUT",))
VAT_LIKE = treatment(buyer_ids=("VAT",))
SCHEME_LIKE = treatment(e_invoice="IRN")
ALL_OF_THEM = treatment(required_registrations=("LUT", "EORI"), buyer_ids=("VAT",), e_invoice="IRN")


def facts(**kw: object) -> InvoiceTaxFacts:
    return InvoiceTaxFacts(issue_date=ON, **kw)  # type: ignore[arg-type]


def kinds(found: list[dict[str, str | None]]) -> list[str | None]:
    return [p["kind"] for p in found]


# ---------------------------------------------------------------- treatment present


def test_no_treatment_when_required_is_treatment_missing() -> None:
    assert problems(None, facts(), required=True) == [{"kind": "treatment_missing"}]


def test_no_treatment_when_the_pack_states_none_asks_for_nothing() -> None:
    """AC7: a pack with no treatments finalises as before."""
    assert problems(None, facts(), required=False) == []


def test_a_treatment_with_no_conditions_has_no_problems() -> None:
    assert problems(treatment(), facts(), required=True) == []


# ---------------------------------------------------------------- AC1, AC2: registrations


def test_ac1_registration_missing() -> None:
    assert problems(LUT_LIKE, facts(), required=True) == [
        {"kind": "registration_missing", "registration": "LUT", **VERIFIED}
    ]


@pytest.mark.parametrize(
    ("valid_from", "valid_to"),
    [
        (None, None),
        (date(2026, 4, 1), date(2027, 3, 31)),
        (ON, ON),  # both ends inclusive
        (None, date(2027, 3, 31)),
        (date(2026, 4, 1), None),
    ],
)
def test_ac1_live_registration_passes(valid_from: date | None, valid_to: date | None) -> None:
    held = [HeldRegistration("LUT", valid_from, valid_to)]
    assert problems(LUT_LIKE, facts(registrations=held), required=True) == []


def test_ac1_a_registration_of_another_type_does_not_count() -> None:
    held = [HeldRegistration("IEC"), HeldRegistration("GSTIN")]
    assert kinds(problems(LUT_LIKE, facts(registrations=held), required=True)) == [
        "registration_missing"
    ]


def test_registration_type_compares_case_insensitively() -> None:
    held = [HeldRegistration("lut")]
    assert problems(LUT_LIKE, facts(registrations=held), required=True) == []


def test_ac2_registration_expired_names_the_end_date() -> None:
    held = [HeldRegistration("LUT", date(2025, 4, 1), date(2026, 3, 31))]
    assert problems(LUT_LIKE, facts(registrations=held), required=True) == [
        {
            "kind": "registration_expired",
            "registration": "LUT",
            "valid_to": "2026-03-31",
            **VERIFIED,
        }
    ]


def test_ac2_expired_reports_the_latest_end_date() -> None:
    held = [
        HeldRegistration("LUT", None, date(2025, 3, 31)),
        HeldRegistration("LUT", None, date(2026, 3, 31)),
    ]
    assert registration_problem("LUT", held, ON) == (
        ProblemKind.REGISTRATION_EXPIRED,
        date(2026, 3, 31),
    )


def test_ac2_an_expired_one_beside_a_live_one_passes() -> None:
    held = [
        HeldRegistration("LUT", None, date(2026, 3, 31)),
        HeldRegistration("LUT", date(2026, 4, 1), date(2027, 3, 31)),
    ]
    assert registration_problem("LUT", held, ON) is None


def test_ac2_valid_to_the_day_before_issue_is_expired() -> None:
    held = [HeldRegistration("LUT", None, date(2026, 11, 30))]
    assert registration_problem("LUT", held, ON) == (
        ProblemKind.REGISTRATION_EXPIRED,
        date(2026, 11, 30),
    )


def test_a_registration_not_started_yet_is_missing() -> None:
    held = [HeldRegistration("LUT", date(2026, 12, 2), None)]
    assert registration_problem("LUT", held, ON) == (ProblemKind.REGISTRATION_MISSING, None)


def test_held_registration_live_on() -> None:
    r = HeldRegistration("LUT", date(2026, 1, 1), date(2026, 12, 31))
    assert (r.live_on(date(2025, 12, 31)), r.live_on(ON), r.live_on(date(2027, 1, 1))) == (
        False,
        True,
        False,
    )


# ---------------------------------------------------------------- AC3: buyer ids


def test_ac3_buyer_id_missing() -> None:
    found = problems(VAT_LIKE, facts(buyer_country="FR"), required=True)
    assert found == [{"kind": "buyer_id_missing", "buyer_id": "VAT", **VERIFIED}]


def test_ac3_buyer_id_of_another_type_is_missing() -> None:
    ids = [{"type": "SIREN", "value": "303265045"}]
    found = problems(VAT_LIKE, facts(buyer_country="FR", buyer_tax_ids=ids), required=True)
    assert kinds(found) == ["buyer_id_missing"]


def test_ac3_buyer_id_invalid_carries_the_value() -> None:
    ids = [{"type": "VAT", "value": FR_VAT_BAD_KEY}]
    found = problems(VAT_LIKE, facts(buyer_country="FR", buyer_tax_ids=ids), required=True)
    assert found == [
        {"kind": "buyer_id_invalid", "buyer_id": "VAT", "value": FR_VAT_BAD_KEY, **VERIFIED}
    ]


@pytest.mark.parametrize("value", [FR_VAT, FR_VAT_ALT])
def test_ac3_valid_buyer_id_passes(value: str) -> None:
    ids = [{"type": "VAT", "value": value}]
    assert problems(VAT_LIKE, facts(buyer_country="FR", buyer_tax_ids=ids), required=True) == []


def test_ac3_one_valid_id_among_several_passes() -> None:
    ids = [{"type": "VAT", "value": FR_VAT_BAD_KEY}, {"type": "vat", "value": FR_VAT}]
    assert buyer_id_problem("VAT", "FR", ids) is None


def test_ac3_the_buyers_own_pack_validates() -> None:
    """A French VAT number checked as if the buyer were German fails the DE format."""
    ids = [{"type": "VAT", "value": FR_VAT}]
    assert buyer_id_problem("VAT", "FR", ids) is None
    assert buyer_id_problem("VAT", "DE", ids) == (ProblemKind.BUYER_ID_INVALID, FR_VAT)


# ---------------------------------------------------------------- AC4 (amended): e-invoice reference


def test_ac4_a_missing_reference_is_never_a_finalise_problem() -> None:
    """Finalise numbers the invoice and the scheme builds its id from that number, so the
    reference can't exist yet: in scope or not, `problems` never lists it."""
    assert problems(SCHEME_LIKE, facts(), required=True) == []
    assert "e_invoice_reference_missing" not in kinds(problems(ALL_OF_THEM, facts(), required=True))


def _scheme(label: str | None) -> EInvoiceScheme:
    return EInvoiceScheme(
        code="IRN",
        name="Synthetic e-invoice",
        issued_through="Synthetic portal",
        destinations=(Destination.ABROAD,),
        reference_label=label,
        provenance=SRC,
    )


def test_ac4_in_scope_the_snapshot_requires_the_reference() -> None:
    assert e_invoice_requirement(SCHEME_LIKE, in_scope=True, scheme=_scheme("Synthetic IRN")) == {
        "scheme": "IRN",
        "label": "Synthetic IRN",
        "required": True,
    }


def test_ac4_the_label_falls_back_to_the_scheme_code() -> None:
    expected = {"scheme": "IRN", "label": "IRN", "required": True}
    assert e_invoice_requirement(SCHEME_LIKE, in_scope=True, scheme=_scheme(None)) == expected
    assert e_invoice_requirement(SCHEME_LIKE, in_scope=True, scheme=None) == expected


def test_ac4_out_of_scope_requires_nothing() -> None:
    assert e_invoice_requirement(SCHEME_LIKE, in_scope=False, scheme=_scheme("IRN")) is None


def test_ac4_a_treatment_without_a_scheme_requires_nothing() -> None:
    assert e_invoice_requirement(treatment(), in_scope=True) is None


def test_send_check_in_scope_without_reference_is_missing() -> None:
    found = e_invoice_reference_problem(
        SCHEME_LIKE, in_scope=True, recorded_scheme=None, reference=None
    )
    assert found == {"kind": "e_invoice_reference_missing", "scheme": "IRN", **VERIFIED}


def test_send_check_out_of_scope_needs_no_reference() -> None:
    assert (
        e_invoice_reference_problem(
            SCHEME_LIKE, in_scope=False, recorded_scheme=None, reference=None
        )
        is None
    )


def test_send_check_with_the_reference_passes() -> None:
    assert (
        e_invoice_reference_problem(
            SCHEME_LIKE, in_scope=True, recorded_scheme="irn", reference="a" * 64
        )
        is None
    )


@pytest.mark.parametrize(
    ("recorded_scheme", "reference"),
    [("OTHER", "x1"), ("IRN", "  ")],
    ids=["another_scheme", "blank"],
)
def test_send_check_another_scheme_or_a_blank_reference_does_not_count(
    recorded_scheme: str, reference: str
) -> None:
    found = e_invoice_reference_problem(
        SCHEME_LIKE, in_scope=True, recorded_scheme=recorded_scheme, reference=reference
    )
    assert found is not None
    assert found["kind"] == "e_invoice_reference_missing"


def test_send_check_carries_a_to_verify_status() -> None:
    rule = treatment(e_invoice="IRN", provenance=TO_VERIFY)
    found = e_invoice_reference_problem(rule, in_scope=True, recorded_scheme=None, reference=None)
    assert found is not None
    assert (found["fact_status"], found["verify"]) == (
        "to_verify",
        "Confirm the synthetic registration rule.",
    )


def test_send_check_a_treatment_without_a_scheme_ignores_scope() -> None:
    assert (
        e_invoice_reference_problem(
            treatment(), in_scope=True, recorded_scheme=None, reference=None
        )
        is None
    )


# ---------------------------------------------------------------- AC5: all together, in order


def test_ac5_every_failure_together_in_order() -> None:
    held = [HeldRegistration("EORI", None, date(2026, 1, 31))]
    ids = [{"type": "VAT", "value": FR_VAT_BAD_KEY}]
    found = problems(
        ALL_OF_THEM,
        facts(registrations=held, buyer_country="FR", buyer_tax_ids=ids),
        required=True,
    )
    assert found == [
        {"kind": "registration_missing", "registration": "LUT", **VERIFIED},
        {
            "kind": "registration_expired",
            "registration": "EORI",
            "valid_to": "2026-01-31",
            **VERIFIED,
        },
        {"kind": "buyer_id_invalid", "buyer_id": "VAT", "value": FR_VAT_BAD_KEY, **VERIFIED},
    ]


def test_ac5_everything_met_passes() -> None:
    held = [HeldRegistration("LUT"), HeldRegistration("EORI", None, date(2027, 1, 31))]
    ids = [{"type": "VAT", "value": FR_VAT}]
    met = facts(registrations=held, buyer_country="FR", buyer_tax_ids=ids)
    assert problems(ALL_OF_THEM, met, required=True) == []


def test_unmet_is_one_422_with_every_problem() -> None:
    found = problems(ALL_OF_THEM, facts(), required=True)
    error = unmet(found)
    assert error.http_status == 422
    assert error.details == {"code": PROBLEM_CODE, "problems": found}
    assert PROBLEM_CODE == "invoice_tax_requirements_unmet"
    assert "agent" not in error.message.lower()


def test_check_outcome_ok() -> None:
    assert CheckOutcome(None).ok
    assert not CheckOutcome(None, [{"kind": "treatment_missing"}]).ok


# ---------------------------------------------------------------- AC6: rules to verify


def test_ac6_to_verify_problems_carry_the_status_and_the_note() -> None:
    rule = treatment(
        required_registrations=("LUT",), buyer_ids=("VAT",), e_invoice="IRN", provenance=TO_VERIFY
    )
    found = problems(rule, facts(buyer_country="FR"), required=True)
    assert kinds(found) == ["registration_missing", "buyer_id_missing"]
    for item in found:
        assert item["fact_status"] == "to_verify"
        assert item["verify"] == "Confirm the synthetic registration rule."


def test_ac6_a_met_to_verify_rule_does_not_block() -> None:
    rule = treatment(required_registrations=("LUT",), provenance=TO_VERIFY)
    assert problems(rule, facts(registrations=[HeldRegistration("LUT")]), required=True) == []


# ---------------------------------------------------------------- snapshot


def test_snapshot_keys_and_values() -> None:
    rule = treatment(legend="Synthetic legend", legend_verbatim=True)
    assert snapshot(rule, date(2026, 12, 5)) == {
        "code": "SYN_EXPORT",
        "name": "Synthetic export",
        "effect": "zero_rated",
        "legal_basis": "Synthetic Act s.1",
        "legend": "Synthetic legend",
        "legend_verbatim": True,
        "status": "verified",
        "sources": ["https://example.test/synthetic-statute"],
        "taken_on": "2026-12-05",
        "e_invoice": None,
    }


def test_snapshot_states_the_e_invoice_requirement() -> None:
    required = e_invoice_requirement(SCHEME_LIKE, in_scope=True, scheme=_scheme("IRN"))
    taken = snapshot(SCHEME_LIKE, ON, e_invoice=required)
    assert taken["e_invoice"] == {"scheme": "IRN", "label": "IRN", "required": True}


def test_snapshot_of_a_to_verify_rule() -> None:
    taken = snapshot(treatment(provenance=TO_VERIFY), ON)
    assert (taken["status"], taken["sources"], taken["legend"]) == (
        FactStatus.TO_VERIFY.value,
        ["Synthetic Act s.9"],
        None,
    )


# ---------------------------------------------------------------- the real packs


def test_in_export_lut_needs_a_live_lut_and_states_the_irn_when_in_scope() -> None:
    pack = get_pack("IN")
    lut = known_treatment(pack, "EXPORT_LUT", direction=TradeDirection.EXPORT, on=ON)
    assert lut is not None
    assert kinds(problems(lut, facts(), required=True)) == ["registration_missing"]
    held = [HeldRegistration("LUT", date(2026, 4, 1), date(2027, 3, 31))]
    assert problems(lut, facts(registrations=held), required=True) == []
    assert lut.e_invoice is not None
    scheme = pack.e_invoice_scheme(lut.e_invoice, ON)
    required = e_invoice_requirement(lut, in_scope=True, scheme=scheme)
    assert required is not None
    assert (required["scheme"], required["required"]) == (lut.e_invoice, True)
    assert required["label"] == ((scheme.reference_label if scheme else None) or lut.e_invoice)


def test_de_intra_eu_supply_needs_the_buyers_vat_id() -> None:
    intra = known_treatment(
        get_pack("DE"), "INTRA_EU_SUPPLY", direction=TradeDirection.EXPORT, on=ON
    )
    assert intra is not None
    assert kinds(problems(intra, facts(buyer_country="FR"), required=True)) == ["buyer_id_missing"]
    ids = [{"type": "VAT", "value": FR_VAT}]
    assert problems(intra, facts(buyer_country="FR", buyer_tax_ids=ids), required=True) == []


# ---------------------------------------------------------------- when a treatment is required

EXPORT_ONLY = treatment("SYN_ABROAD", destinations=(Destination.ABROAD,))
UNION_B2B = treatment(
    "SYN_UNION_B2B", destinations=(Destination.UNION,), buyer_ids=("VAT",), buyer_registered=True
)


def _selection(
    *treatments: TaxTreatment, dest: Destination, buyer_id_types: tuple[str, ...] = ()
) -> Selection:
    pack = dataclasses.replace(get_pack("DE"), tax_treatments=treatments)
    return select(
        pack, direction=TradeDirection.EXPORT, on=ON, dest=dest, buyer_id_types=buyer_id_types
    )


def test_a_treatment_that_applies_and_none_chosen_is_required() -> None:
    chosen = _selection(EXPORT_ONLY, dest=Destination.ABROAD)
    assert treatment_required(chosen, None)


def test_a_supply_no_stated_treatment_covers_asks_for_nothing() -> None:
    """A domestic sale, or a sale to an unregistered buyer in the union, when the pack states
    only export and union B2B treatments: there is nothing to choose."""
    domestic = _selection(EXPORT_ONLY, UNION_B2B, dest=Destination.DOMESTIC)
    assert not treatment_required(domestic, None)
    b2c = _selection(EXPORT_ONLY, UNION_B2B, dest=Destination.UNION)
    assert not treatment_required(b2c, None)
    b2b = _selection(EXPORT_ONLY, UNION_B2B, dest=Destination.UNION, buyer_id_types=("VAT",))
    assert treatment_required(b2b, None)


def test_a_stored_code_the_pack_no_longer_offers_is_required() -> None:
    domestic = _selection(EXPORT_ONLY, dest=Destination.DOMESTIC)
    assert treatment_required(domestic, "RETIRED_TREATMENT")


def test_a_pack_with_no_treatments_never_requires_one() -> None:
    none = _selection(dest=Destination.ABROAD)
    assert not treatment_required(none, None)
    assert not treatment_required(none, "RETIRED_TREATMENT")
