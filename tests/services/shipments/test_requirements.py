"""Required documents (ADR 0041): status from documents, shipment facts for the rule engine, and
the docs -> customs guard. Pure: no database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.rules_constants import PackingMaterial, PaymentMethod, ProductFlag
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    RequiredDocStatus,
    ShipmentStatus,
    Track,
)
from app.core.shipment_status import TrackSnapshot
from app.models.shipment import Shipment
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.shipment_requirement import CargoFact, DocumentFact
from app.rules.requirements import required_documents
from app.rules.starter import starter_snapshots
from app.services.shipments import tracks
from app.services.shipments.requirements import (
    UNKNOWN_COUNTRY,
    document_status,
    live_status,
    rule_facts,
)

T = datetime(2026, 12, 1, tzinfo=UTC)


def doc(code: str, status: str, minutes: int = 0) -> DocumentFact:
    return DocumentFact(uuid.uuid4(), code, status, T + timedelta(minutes=minutes))


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("not_started", RequiredDocStatus.MISSING),
        ("requested", RequiredDocStatus.MISSING),
        ("rejected", RequiredDocStatus.MISSING),
        ("draft", RequiredDocStatus.RECEIVED),
        ("in_review", RequiredDocStatus.IN_REVIEW),
        ("discrepancy", RequiredDocStatus.IN_REVIEW),
        ("approved", RequiredDocStatus.APPROVED),
        ("issued", RequiredDocStatus.APPROVED),
        ("submitted", RequiredDocStatus.APPROVED),
        ("accepted", RequiredDocStatus.APPROVED),
    ],
)
def test_document_status_maps_to_requirement_status(
    status: str, expected: RequiredDocStatus
) -> None:
    d = doc("CI", status)
    assert document_status("CI", [d]) == (expected, d.id)


def test_no_document_of_the_type_is_missing() -> None:
    assert document_status("CI", [doc("PL", "approved")]) == (RequiredDocStatus.MISSING, None)


def test_the_best_document_wins_and_ties_go_to_the_newest() -> None:
    old, new, review = (
        doc("COA", "approved", 1),
        doc("COA", "approved", 5),
        doc("COA", "in_review", 9),
    )
    assert document_status("COA", [old, review, new]) == (RequiredDocStatus.APPROVED, new.id)


def _row(code: str = "CI", *, waived: str | None = None) -> ShipmentDocRequirement:
    return ShipmentDocRequirement(document_type_code=code, waived_reason=waived)


def test_a_waiver_wins_over_the_documents() -> None:
    d = doc("CI", "in_review")
    assert live_status(_row(waived="Buyer accepts copies"), [d]) == (RequiredDocStatus.WAIVED, d.id)
    assert live_status(_row(), [d]) == (RequiredDocStatus.IN_REVIEW, d.id)


def shipment(**kw: object) -> Shipment:
    data: dict[str, object] = {
        "trade_direction": "export",
        "origin_country": None,
        "destination_country": "de",
        "mode": "sea",
        "incoterm": "CIF",
        "payment_method": "lc_sight",
        "lc_id": None,
        "packing_material": None,
    }
    data.update(kw)
    return Shipment(**data)


def test_rule_facts_fill_the_export_origin_from_the_tenant() -> None:
    facts = rule_facts(shipment(), [], "IN")
    assert (facts.origin_country, facts.destination_country) == ("IN", "DE")
    assert facts.payment_method is PaymentMethod.LC_SIGHT
    assert facts.has_lc is True


def test_an_import_without_origin_is_unknown_never_guessed() -> None:
    facts = rule_facts(shipment(trade_direction="import", destination_country="IN"), [], "IN")
    assert facts.origin_country == UNKNOWN_COUNTRY


@pytest.mark.parametrize(
    ("shipment_value", "rule_value"),
    [("cad", PaymentMethod.DP), ("open_account", PaymentMethod.OPEN_ACCOUNT)],
)
def test_payment_methods_map(shipment_value: str, rule_value: PaymentMethod) -> None:
    assert (
        rule_facts(shipment(payment_method=shipment_value), [], "IN").payment_method is rule_value
    )


@pytest.mark.parametrize(
    ("packing", "expected"),
    [
        ("wood_ispm15", [PackingMaterial.WOOD]),
        ("non_wood", [PackingMaterial.NON_WOOD]),
        ("mixed", [PackingMaterial.MIXED]),
        ("bulk", []),
        (None, []),
    ],
)
def test_packing_maps(packing: str | None, expected: list[PackingMaterial]) -> None:
    assert rule_facts(shipment(packing_material=packing), [], "IN").packing_materials == expected


def test_cargo_gives_hs_codes_categories_and_flags() -> None:
    cargo = [
        CargoFact("3907.30", "chemicals", True, ("perishable", "not-a-flag")),
        CargoFact("390730", "chemicals", False, ()),
        CargoFact(None, None, False, ()),
    ]
    facts = rule_facts(shipment(lc_id=uuid.uuid4(), payment_method="advance"), cargo, "IN")
    assert facts.hs_codes == ["390730"]
    assert [c.value for c in facts.product_categories] == ["chemicals"]
    assert set(facts.product_flags) == {ProductFlag.DANGEROUS_GOODS, ProductFlag.PERISHABLE}
    assert facts.has_lc is True


def test_changing_the_destination_changes_the_requirements_deterministically() -> None:
    packs = starter_snapshots()
    to_eu = [
        d.document_type_code for d in required_documents(rule_facts(shipment(), [], "IN"), packs)
    ]
    again = [
        d.document_type_code for d in required_documents(rule_facts(shipment(), [], "IN"), packs)
    ]
    to_us = [
        d.document_type_code
        for d in required_documents(rule_facts(shipment(destination_country="US"), [], "IN"), packs)
    ]
    assert to_eu == again
    assert "ENS" in to_eu
    assert "ENS" not in to_us
    assert set(to_us) != set(to_eu)


# ---------------------------------------------------------------- filing guard (ADR 0071)


def _facts(**kw: object) -> tracks.TrackFacts:
    snapshot = TrackSnapshot(
        status=ShipmentStatus.OPEN,
        ops=OpsState.BOOKED,
        documents=DocumentsState.IN_PROGRESS,
        money=MoneyState.NOT_INVOICED,
        regulatory=RegulatoryState.NOT_STARTED,
    )
    return tracks.TrackFacts(snapshot=snapshot, **kw)  # type: ignore[arg-type]


def test_filing_needs_every_outstanding_pre_shipment_document() -> None:
    facts = _facts(pre_shipment_outstanding=("CI", "PL"))
    with pytest.raises(tracks.GuardFailedError) as err:
        tracks.decide(facts, Track.REGULATORY, RegulatoryState.FILED)
    assert err.value.missing == ("document:CI", "document:PL")
    assert "Commercial invoice approved or waived" in err.value.message


def test_filing_passes_once_documents_are_done() -> None:
    move = tracks.decide(_facts(), Track.REGULATORY, RegulatoryState.FILED)
    assert move.to_state == RegulatoryState.FILED


def test_drafting_ignores_documents() -> None:
    facts = tracks.TrackFacts(
        snapshot=TrackSnapshot(
            status=ShipmentStatus.OPEN,
            ops=OpsState.BOOKED,
            documents=DocumentsState.NOT_STARTED,
            money=MoneyState.NOT_INVOICED,
            regulatory=RegulatoryState.NOT_STARTED,
        ),
        pre_shipment_outstanding=("CI",),
    )
    move = tracks.decide(facts, Track.DOCUMENTS, DocumentsState.IN_PROGRESS)
    assert move.to_state == DocumentsState.IN_PROGRESS
