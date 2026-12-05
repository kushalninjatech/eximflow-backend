"""The finalise checks, pure (ADR 0281 amendment, #60): treatment present, seller registrations
live on the issue date, buyer ids accepted by the buyer's own pack, the e-invoice reference when
the entity is in scope, `to_verify` rules flagged, and the snapshot. Synthetic treatments plus
the real IN and EU treatments; all data is synthetic."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.constants import TradeDirection
from app.packs.facts import Destination, FactStatus, TaxEffect, TaxTreatment, to_verify, verified
from app.packs.registry import get_pack
from app.services.invoice_tax.checks import (
    PROBLEM_CODE,
    CheckOutcome,
    HeldRegistration,
    InvoiceTaxFacts,
    ProblemKind,
    buyer_id_problem,
    problems,
    registration_problem,
    snapshot,
    unmet,
)
from app.services.invoice_tax.selection import known_treatment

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


# ---------------------------------------------------------------- AC4: e-invoice reference


def test_ac4_in_scope_without_reference_is_missing() -> None:
    found = problems(SCHEME_LIKE, facts(e_invoice_in_scope=True), required=True)
    assert found == [{"kind": "e_invoice_reference_missing", "scheme": "IRN", **VERIFIED}]


def test_ac4_out_of_scope_needs_no_reference() -> None:
    assert problems(SCHEME_LIKE, facts(e_invoice_in_scope=False), required=True) == []


def test_ac4_in_scope_with_the_reference_passes() -> None:
    recorded = facts(e_invoice_in_scope=True, e_invoice_scheme="IRN", e_invoice_reference="a" * 64)
    assert problems(SCHEME_LIKE, recorded, required=True) == []


def test_ac4_a_reference_of_another_scheme_does_not_count() -> None:
    other = facts(e_invoice_in_scope=True, e_invoice_scheme="OTHER", e_invoice_reference="x1")
    assert kinds(problems(SCHEME_LIKE, other, required=True)) == ["e_invoice_reference_missing"]


def test_ac4_a_blank_reference_does_not_count() -> None:
    blank = facts(e_invoice_in_scope=True, e_invoice_scheme="IRN", e_invoice_reference="  ")
    assert kinds(problems(SCHEME_LIKE, blank, required=True)) == ["e_invoice_reference_missing"]


def test_ac4_a_treatment_without_a_scheme_ignores_scope() -> None:
    assert problems(treatment(), facts(e_invoice_in_scope=True), required=True) == []


# ---------------------------------------------------------------- AC5: all together, in order


def test_ac5_every_failure_together_in_order() -> None:
    held = [HeldRegistration("EORI", None, date(2026, 1, 31))]
    ids = [{"type": "VAT", "value": FR_VAT_BAD_KEY}]
    found = problems(
        ALL_OF_THEM,
        facts(registrations=held, buyer_country="FR", buyer_tax_ids=ids, e_invoice_in_scope=True),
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
        {"kind": "e_invoice_reference_missing", "scheme": "IRN", **VERIFIED},
    ]


def test_ac5_everything_met_passes() -> None:
    held = [HeldRegistration("LUT"), HeldRegistration("EORI", None, date(2027, 1, 31))]
    ids = [{"type": "VAT", "value": FR_VAT}]
    met = facts(
        registrations=held,
        buyer_country="FR",
        buyer_tax_ids=ids,
        e_invoice_in_scope=True,
        e_invoice_scheme="irn",
        e_invoice_reference="b" * 64,
    )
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
    found = problems(rule, facts(buyer_country="FR", e_invoice_in_scope=True), required=True)
    assert kinds(found) == [
        "registration_missing",
        "buyer_id_missing",
        "e_invoice_reference_missing",
    ]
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
    }


def test_snapshot_of_a_to_verify_rule() -> None:
    taken = snapshot(treatment(provenance=TO_VERIFY), ON)
    assert (taken["status"], taken["sources"], taken["legend"]) == (
        FactStatus.TO_VERIFY.value,
        ["Synthetic Act s.9"],
        None,
    )


# ---------------------------------------------------------------- the real packs


def test_in_export_lut_needs_a_live_lut_and_the_irn_when_in_scope() -> None:
    lut = known_treatment(get_pack("IN"), "EXPORT_LUT", direction=TradeDirection.EXPORT, on=ON)
    assert lut is not None
    assert kinds(problems(lut, facts(e_invoice_in_scope=True), required=True)) == [
        "registration_missing",
        "e_invoice_reference_missing",
    ]
    held = [HeldRegistration("LUT", date(2026, 4, 1), date(2027, 3, 31))]
    assert problems(lut, facts(registrations=held), required=True) == []


def test_de_intra_eu_supply_needs_the_buyers_vat_id() -> None:
    intra = known_treatment(
        get_pack("DE"), "INTRA_EU_SUPPLY", direction=TradeDirection.EXPORT, on=ON
    )
    assert intra is not None
    assert kinds(problems(intra, facts(buyer_country="FR"), required=True)) == ["buyer_id_missing"]
    ids = [{"type": "VAT", "value": FR_VAT}]
    assert problems(intra, facts(buyer_country="FR", buyer_tax_ids=ids), required=True) == []
