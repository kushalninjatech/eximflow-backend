"""The webhook event catalogue (ADR 0147): allow-listed, policy-redacted thin payloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.core import copy
from app.core.access_policy import AccessPolicy, FieldClass, HiddenField
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.core.webhook_events import (
    BY_KEY,
    BY_SOURCE,
    CATALOGUE,
    SOURCE_TYPES,
    blocked_by_cost,
    envelope,
    project,
    readable,
    sample,
)

SHIP = uuid.uuid4()


def test_every_event_has_a_label_and_each_domain_event_feeds_one_public_event() -> None:
    keys = [s.key for s in CATALOGUE]
    assert len(keys) == len(set(keys))
    for spec in CATALOGUE:
        assert spec.key in copy.WEBHOOK_EVENT_LABELS
        assert spec.sources
    # One delivery per (subscription, domain event): the event id is the webhook id.
    assert all(len(specs) == 1 for specs in BY_SOURCE.values())
    assert frozenset(BY_SOURCE) == SOURCE_TYPES
    assert "webhook.test" in copy.WEBHOOK_EVENT_LABELS


def test_the_required_events_exist() -> None:
    for key in (
        "shipment.track_changed",
        "document.finalized",
        "invoice.finalized",
        "payment.received",
        "approval.decided",
    ):
        assert key in BY_KEY


def test_the_catalogue_is_exactly_these_events() -> None:
    assert {s.key for s in CATALOGUE} == {
        "shipment.created",
        "shipment.track_changed",
        "document.finalized",
        "invoice.finalized",
        "payment.received",
        "approval.decided",
        "goods_receipt.posted",
        "party.created",
        "party.updated",
        "quotation.created",
        "sales_order.created",
        "vendor_bill.created",
        "vendor_bill.matched",
        "payment_out.created",
        "lot.allocated",
        "lot.allocation_released",
        "advance.applied",
        "advance.released",
        "sample.dispatched",
    }


def test_projection_keeps_only_allow_listed_fields_and_links_the_object() -> None:
    spec = BY_KEY["shipment.track_changed"]
    data = project(
        spec,
        source_type="shipment.track_changed",
        subject_id=SHIP,
        payload={
            "track": "documents",
            "from": "pending",
            "to": "complete",
            "track_changes": [{"secret": "x"}],
            "unit_cost": "1.00",
        },
        policy=AccessPolicy.for_role(Role.OWNER),
        api_prefix="/api/v1",
    )
    assert data == {
        "object": {"type": "shipment", "id": str(SHIP), "url": f"/api/v1/shipments/{SHIP}"},
        "track": "documents",
        "from": "pending",
        "to": "complete",
    }


def test_derived_fields_name_the_decision() -> None:
    spec = BY_KEY["approval.decided"]
    approved = project(
        spec,
        source_type="approval.approved",
        subject_id=SHIP,
        payload={"action_type": "send_message", "status": "approved", "summary": "x"},
        policy=AccessPolicy.for_role(Role.VIEWER),
        api_prefix="/api/v1",
    )
    assert approved["decision"] == "approved"
    assert "summary" not in approved


def test_readable_follows_the_role_and_cost_documents_follow_the_policy() -> None:
    viewer = AccessPolicy.for_role(Role.VIEWER)
    assert readable(BY_KEY["shipment.track_changed"], viewer)
    assert not readable(BY_KEY["invoice.finalized"], viewer)
    assert readable(BY_KEY["invoice.finalized"], AccessPolicy.for_role(Role.FINANCE))
    finalized = BY_KEY["document.finalized"]
    assert blocked_by_cost(finalized, viewer, cost_bearing=True)
    assert not blocked_by_cost(finalized, viewer, cost_bearing=False)
    finance_no_suppliers = AccessPolicy.build(
        permissions_for(Role.FINANCE), [HiddenField(FieldClass.SUPPLIER)]
    )
    assert blocked_by_cost(finalized, finance_no_suppliers, cost_bearing=True)
    assert not blocked_by_cost(finalized, AccessPolicy.for_role(Role.FINANCE), cost_bearing=True)
    assert not blocked_by_cost(BY_KEY["shipment.created"], viewer, cost_bearing=True)


def test_envelope_and_samples() -> None:
    event_id = uuid.uuid4()
    body = envelope(
        event_id=event_id,
        event_type="payment.received",
        occurred_at=datetime(2026, 12, 2, tzinfo=UTC),
        workspace_id=SHIP,
        data={"object": {"type": "payment", "id": "p"}},
    )
    assert body["id"] == str(event_id)
    assert body["type"] == "payment.received"
    assert body["workspace_id"] == str(SHIP)
    assert body["schema_version"]
    for spec in CATALOGUE:
        example = sample(spec)
        assert example["object"]["type"] == spec.subject_type
