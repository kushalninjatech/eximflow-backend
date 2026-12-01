"""Validation of the access and company setup request bodies."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.access import ApprovalLimitsUpdate, InvitationCreate, MeUpdate
from app.schemas.auth import TenantUpdate
from app.schemas.company import (
    BankVerify,
    CompanyBankAccountCreate,
    CompanyBankAccountUpdate,
    PaymentTermCreate,
    PaymentTermUpdate,
    RegistrationCreate,
    RegistrationUpdate,
)


def test_me_update_checks_time_zone_phone_and_language() -> None:
    ok = MeUpdate(timezone="Asia/Kolkata", phone="+919812345678", language="hi")
    assert ok.timezone == "Asia/Kolkata"
    for bad in (
        {"timezone": "Mars/Base"},
        {"phone": "09812345678"},
        {"language": "Hindi"},
        {"full_name": None},
        {"email": "x@example.test"},
    ):
        with pytest.raises(ValidationError):
            MeUpdate(**bad)


def test_invitation_email_is_lower_cased_and_role_checked() -> None:
    assert InvitationCreate(email="Asha@Example.TEST", role="sales").email == "asha@example.test"
    assert InvitationCreate(email="a@example.test", role="ops").role.value == "operations"
    with pytest.raises(ValidationError):
        InvitationCreate(email="not-an-email", role="sales")
    with pytest.raises(ValidationError):
        InvitationCreate(email="a@example.test", role="superuser")


@pytest.mark.parametrize(
    "body",
    [
        {"role_limits": [{"role": "finance", "amount": "1", "currency": "USD"}] * 2},
        {"role_limits": [{"role": "owner", "amount": "1", "currency": "USD"}]},
        {"role_limits": [{"role": "finance", "amount": "-1", "currency": "USD"}]},
        {"margin_floor_pct": "101"},
        {"payment_threshold": {"amount": "10", "currency": "dollars"}},
        {"role_limits": [{"role": "finance", "amount": 1.5, "currency": "USD"}]},
    ],
)
def test_approval_limits_validation(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ApprovalLimitsUpdate(**body)


def test_signatories_need_exactly_one_default() -> None:
    two = [
        {"name": "A", "designation": "Director", "is_default": True},
        {"name": "B", "designation": "Partner", "is_default": True},
    ]
    with pytest.raises(ValidationError):
        TenantUpdate(signatories=two)
    with pytest.raises(ValidationError):
        TenantUpdate(signatories=[{"name": "A", "designation": "Director"}])
    assert TenantUpdate(signatories=[{**two[0]}]).signatories is not None
    assert TenantUpdate(signatories=[]).signatories == []


def test_registration_dates_and_type() -> None:
    reg = RegistrationCreate(type_code=" lut ", number="AD2703190001234", valid_to="2027-03-31")
    assert reg.type_code == "LUT"
    with pytest.raises(ValidationError):
        RegistrationCreate(
            type_code="LUT", number="x", valid_from="2027-01-01", valid_to="2026-01-01"
        )
    with pytest.raises(ValidationError):
        RegistrationUpdate(number=None)


def test_bank_account_required_fields() -> None:
    base = {
        "label": "EUR main",
        "currency": "eur",
        "country": "de",
        "account_holder": "Synthetic Exports",
        "bank_name": "Synthetic Bank",
    }
    assert CompanyBankAccountCreate(**base).currency == "EUR"
    with pytest.raises(ValidationError):
        CompanyBankAccountCreate(**{k: v for k, v in base.items() if k != "bank_name"})
    with pytest.raises(ValidationError):
        CompanyBankAccountUpdate(label=None)
    with pytest.raises(ValidationError):
        BankVerify(method="email", note="called them")


def test_payment_term_components_are_checked() -> None:
    term = PaymentTermCreate(
        name="30/70",
        components=[
            {"kind": "advance", "percent": "30"},
            {"kind": "open_account", "percent": "70", "days": 60, "trigger": "bl_date"},
        ],
    )
    assert len(term.components) == 2
    with pytest.raises(ValidationError, match="add up to 100"):
        PaymentTermCreate(name="x", components=[{"kind": "advance", "percent": "30"}])
    with pytest.raises(ValidationError, match="number of days"):
        PaymentTermCreate(name="x", components=[{"kind": "da", "percent": "100"}])
    with pytest.raises(ValidationError):
        PaymentTermUpdate(name=None)
    assert PaymentTermUpdate(description="Net 30").components is None
