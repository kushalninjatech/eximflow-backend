"""Request schema validation without the database."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.constants import Role
from app.schemas.auth import MemberUpdate, TenantProvision, TenantUpdate
from app.schemas.party import ContactCreate, PartyCreate, PartyUpdate
from app.schemas.product import DGInfoWrite, ProductCreate, ProductUpdate
from app.services.idempotency_service import request_hash

PARTY: dict[str, Any] = {"legal_name": "Synthetic Co", "roles": ["customer"], "country": "IN"}


def test_party_roles_deduplicated_in_order() -> None:
    p = PartyCreate(**{**PARTY, "roles": ["supplier", "customer", "supplier"]})
    assert p.roles == ["supplier", "customer"]


@pytest.mark.parametrize(
    "bad",
    [
        {"roles": []},
        {"country": "IND"},
        {"credit_limit_amount": "10"},
        {"credit_limit_currency": "USD"},
        {"credit_limit_amount": "-1", "credit_limit_currency": "USD"},
        {"tax_ids": [{"type": "X", "value": "1"}]},
        {"email_domains": ["localhost"]},
        {"extra": True},
    ],
)
def test_party_create_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PartyCreate(**{**PARTY, **bad})


def test_party_credit_limit_needs_both_parts() -> None:
    p = PartyCreate(**PARTY, credit_limit_amount=Decimal("1000"), credit_limit_currency="usd")
    assert p.credit_limit_currency == "USD"


def test_party_update_partial_and_required_fields() -> None:
    assert PartyUpdate(notes="x").model_dump(exclude_unset=True) == {"notes": "x"}
    with pytest.raises(ValidationError):
        PartyUpdate(country=None)
    with pytest.raises(ValidationError):
        PartyUpdate(credit_limit_amount=Decimal("5"))


@pytest.mark.parametrize(
    ("data", "ok"),
    [
        ({"name": "A", "email": "A@Example.TEST"}, True),
        ({"name": "A", "phone": "+12025550123"}, True),
        ({"name": "A", "whatsapp": "+919800000001"}, True),
        ({"name": "A"}, False),
        ({"name": "A", "phone": "0123"}, False),
        ({"name": "A", "email": "a@b"}, False),
        ({"name": "", "email": "a@example.test"}, False),
    ],
)
def test_contact_create(data: dict[str, Any], ok: bool) -> None:
    if ok:
        c = ContactCreate(**data)
        if c.email:
            assert c.email == c.email.lower()
    else:
        with pytest.raises(ValidationError):
            ContactCreate(**data)


def test_product_weight_needs_unit_and_rejects_floats_precision() -> None:
    base = {"sku": "S-1", "name": "N", "unit": "kgm"}
    assert ProductCreate(**base).unit == "KGM"
    with pytest.raises(ValidationError):
        ProductCreate(**base, net_weight_per_unit=Decimal("1"))
    with pytest.raises(ValidationError):
        ProductCreate(**base, net_weight_per_unit=Decimal("0.00001"), weight_unit="KGM")
    with pytest.raises(ValidationError):
        ProductUpdate(name=None)


@pytest.mark.parametrize(
    ("field", "value"),
    [("un_number", "12345"), ("imdg_class", "0"), ("imdg_class", "1.7"), ("packing_group", "iv")],
)
def test_dg_info_rejects(field: str, value: str) -> None:
    base = {"un_number": "1090", "proper_shipping_name": "ACETONE", "imdg_class": "3"}
    with pytest.raises(ValidationError):
        DGInfoWrite(**{**base, field: value})


@pytest.mark.parametrize("cls", ["2.1", "6.1", "9", "1.4"])
def test_dg_classes_accepted(cls: str) -> None:
    assert DGInfoWrite(un_number="1090", proper_shipping_name="X", imdg_class=cls).imdg_class == cls


def test_member_update_limit_and_currency_together() -> None:
    with pytest.raises(ValidationError):
        MemberUpdate(approval_limit_amount=Decimal("10"))
    # The old `ops` value still parses, as the renamed role (ADR 0077).
    assert MemberUpdate(role="ops").role is Role.OPERATIONS
    assert MemberUpdate(role="operations").role is Role.OPERATIONS


def test_tenant_update_and_provision() -> None:
    with pytest.raises(ValidationError):
        TenantUpdate(fiscal_year_start_month=0)
    with pytest.raises(ValidationError):
        TenantProvision(
            name="X",
            slug="Bad Slug",
            country="IN",
            base_currency="INR",
            owner_email="o@example.test",
            owner_name="O",
            owner_auth_provider="fake",
            owner_auth_subject="s",
        )


def test_request_hash_is_stable_and_body_sensitive() -> None:
    a = PartyCreate(**PARTY)
    b = PartyCreate(**{**PARTY, "legal_name": "Other"})
    assert request_hash("post", "/x", a) == request_hash("POST", "/x", a)
    assert request_hash("POST", "/x", a) != request_hash("POST", "/x", b)
    assert request_hash("POST", "/x", a) != request_hash("POST", "/y", a)
    assert len(request_hash("POST", "/x", None)) == 64
