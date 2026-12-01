"""Parties-block defaults from the Incoterm (Incoterms 2020, ADR 0090)."""

from __future__ import annotations

import uuid

import pytest

from app.core.execution_constants import FreightTerms, InsuranceResponsibility
from app.schemas.shipment import ShipmentCreate
from app.services.shipments.terms import (
    default_freight_terms,
    default_insurance,
    with_incoterm_defaults,
)

P, C = FreightTerms.PREPAID, FreightTerms.COLLECT
S, B = InsuranceResponsibility.SELLER, InsuranceResponsibility.BUYER


@pytest.mark.parametrize(
    ("incoterm", "freight", "insurance"),
    [
        ("EXW", C, B),
        ("FCA", C, B),
        ("FAS", C, B),
        ("FOB", C, B),
        ("CFR", P, B),
        ("CPT", P, B),
        ("CIF", P, S),
        ("CIP", P, S),
        ("DAP", P, S),
        ("DPU", P, S),
        ("DDP", P, S),
    ],
)
def test_defaults_per_incoterm(
    incoterm: str, freight: FreightTerms, insurance: InsuranceResponsibility
) -> None:
    assert default_freight_terms(incoterm) is freight
    assert default_insurance(incoterm) is insurance


def test_unknown_incoterm_has_no_default() -> None:
    assert default_freight_terms("XXX") is None
    assert default_insurance("XXX") is None


def _create(**kw: object) -> ShipmentCreate:
    return ShipmentCreate.model_validate(
        {
            "customer_id": uuid.uuid4(),
            "destination_country": "DE",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
            **kw,
        }
    )


def test_defaults_fill_only_what_was_not_given() -> None:
    filled = with_incoterm_defaults(_create())
    assert (filled.freight_terms, filled.insurance_responsibility) == (C, B)
    kept = with_incoterm_defaults(_create(freight_terms="prepaid", insurance_responsibility=None))
    assert kept.freight_terms is P
    assert kept.insurance_responsibility is None
