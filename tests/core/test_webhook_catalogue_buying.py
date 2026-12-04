"""Buying-side webhook events (ADR 0147 amendment): catalogue shape, allow-lists, no costs."""

from __future__ import annotations

import re
import uuid

import pytest

from app.core.access_policy import AccessPolicy
from app.core.constants import Role
from app.core.permissions import Permission
from app.core.webhook_events import BY_KEY, BY_SOURCE, SCHEMA_VERSION, project, readable, sample

NEW = {
    "vendor_bill.created": ("vendor_bill.created", "vendor_bill", "/vendor-bills/{id}"),
    "vendor_bill.matched": ("vendor_bill.matched", "vendor_bill", "/vendor-bills/{id}"),
    "payment_out.created": (
        "outgoing_payment.drafted",
        "outgoing_payment",
        "/outgoing-payments/{id}",
    ),
    "lot.allocated": ("lot.allocated", "lot", "/lots/{id}"),
    "lot.allocation_released": ("lot.allocation_released", "lot", "/lots/{id}"),
    "advance.applied": ("advance.applied", "advance", "/advances/{id}"),
    "advance.released": ("advance.released", "advance", "/advances/{id}"),
    "sample.dispatched": ("sample.dispatched", "sample", "/samples/{id}"),
}
FORBIDDEN = re.compile(r"cost|margin|price|amount|total|supplier|payee|bank", re.I)
OWNER = AccessPolicy.for_role(Role.OWNER)


@pytest.mark.parametrize("key", sorted(NEW))
def test_each_event_is_in_the_catalogue_with_its_source_subject_and_path(key: str) -> None:
    source, subject, path = NEW[key]
    spec = BY_KEY[key]
    assert spec.sources == frozenset({source})
    assert BY_SOURCE[source] == (spec,)
    assert (spec.subject_type, spec.path) == (subject, path)


@pytest.mark.parametrize("key", sorted(NEW))
def test_no_field_names_a_cost_margin_or_amount(key: str) -> None:
    assert not [f for f in BY_KEY[key].fields if FORBIDDEN.search(f)]


def test_bills_and_payments_out_need_cost_and_supplier_visibility() -> None:
    for key in ("vendor_bill.created", "vendor_bill.matched", "payment_out.created"):
        assert BY_KEY[key].payables
    assert BY_KEY["vendor_bill.created"].requires is Permission.TRADE_READ
    viewer = AccessPolicy.for_role(Role.VIEWER)
    assert not readable(BY_KEY["vendor_bill.created"], viewer)
    assert not readable(BY_KEY["payment_out.created"], viewer)
    assert readable(BY_KEY["lot.allocated"], viewer)
    assert readable(BY_KEY["vendor_bill.created"], OWNER)
    assert readable(BY_KEY["payment_out.created"], AccessPolicy.for_role(Role.FINANCE))


def test_projection_drops_everything_not_allow_listed() -> None:
    lot = uuid.uuid4()
    data = project(
        BY_KEY["lot.allocated"],
        source_type="lot.allocated",
        subject_id=lot,
        payload={"ref": "L-1", "quantity": "5", "unit": "KG", "unit_cost": "9", "x": 1},
        policy=OWNER,
        api_prefix="/api/v1",
    )
    assert data == {
        "object": {"type": "lot", "id": str(lot), "url": f"/api/v1/lots/{lot}"},
        "ref": "L-1",
        "quantity": "5",
        "unit": "KG",
    }


def test_advance_events_link_the_advance_not_the_receipt_they_are_logged_on() -> None:
    payment, advance = uuid.uuid4(), uuid.uuid4()
    data = project(
        BY_KEY["advance.released"],
        source_type="advance.released",
        subject_id=payment,
        payload={"advance_id": str(advance), "label": "x"},
        policy=OWNER,
        api_prefix="/api/v1",
    )
    assert data["object"] == {
        "type": "advance",
        "id": str(advance),
        "url": f"/api/v1/advances/{advance}",
    }
    assert "label" not in data


def test_samples_and_schema_version() -> None:
    assert re.fullmatch(r"2026-12-\d\d", SCHEMA_VERSION)
    assert SCHEMA_VERSION >= "2026-12-04"
    for key in NEW:
        assert sample(BY_KEY[key])["object"]["type"] == NEW[key][1]


def test_an_advance_event_without_a_usable_advance_id_links_nothing() -> None:
    receipt = uuid.uuid4()
    for payload in ({}, {"advance_id": "not-a-uuid"}):
        data = project(
            BY_KEY["advance.released"],
            source_type="advance.released",
            subject_id=receipt,
            payload=payload,
            policy=OWNER,
            api_prefix="/api/v1",
        )
        assert data["object"] == {"type": "advance", "id": None}
