"""Request validation of masters-ext (ADRs 0130-0132)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.credit import CreditLimitCreate, CreditLimitUpdate
from app.schemas.entity import (
    EntityCreate,
    EntityUpdate,
    LocationCreate,
    LocationUpdate,
    MemberEntitiesWrite,
)
from app.schemas.party_kyc import KycDocumentCreate, KycDocumentUpdate
from app.schemas.party_merge import MergeRequest

ENTITY = {"code": " dxb-1 ", "legal_name": "Synthetic FZE", "country": "ae", "base_currency": "aed"}
LOCATION = {
    "code": "wh_1",
    "name": "WH",
    "kind": "warehouse",
    "line1": "x",
    "city": "y",
    "country": "in",
}


def test_entity_codes_and_countries_are_normalised() -> None:
    entity = EntityCreate.model_validate(ENTITY)
    assert (entity.code, entity.country, entity.base_currency) == ("DXB-1", "AE", "AED")
    assert entity.timezone == "UTC"


@pytest.mark.parametrize(
    "patch",
    [
        {"code": "-BAD"},
        {"code": "TOO-LONG-CODE-X"},
        {"timezone": "Mars/Olympus"},
        {"fiscal_year_start_month": 13},
        {"unknown": 1},
    ],
)
def test_entity_create_rejects(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        EntityCreate.model_validate({**ENTITY, **patch})


@pytest.mark.parametrize("patch", [{"is_default": False}, {"legal_name": None}, {"code": None}])
def test_entity_update_rejects(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        EntityUpdate.model_validate(patch)


def test_entity_update_accepts_becoming_the_default() -> None:
    assert EntityUpdate.model_validate({"is_default": True}).is_default is True


def test_location_schemas() -> None:
    created = LocationCreate.model_validate(LOCATION)
    assert created.code == "WH_1"
    assert created.timezone is None
    with pytest.raises(ValidationError):
        LocationCreate.model_validate({**LOCATION, "kind": "office"})
    with pytest.raises(ValidationError):
        LocationCreate.model_validate({**LOCATION, "phone": "12345"})
    with pytest.raises(ValidationError):
        LocationUpdate.model_validate({"city": None})
    assert LocationUpdate.model_validate({"timezone": "Asia/Dubai"}).timezone == "Asia/Dubai"


def test_member_entities_may_be_cleared() -> None:
    assert MemberEntitiesWrite.model_validate({"entity_ids": None}).entity_ids is None
    ids = [str(uuid.uuid4())]
    assert len(MemberEntitiesWrite.model_validate({"entity_ids": ids}).entity_ids or []) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"amount": "0", "currency": "USD"},
        {"amount": 1.5, "currency": "USD"},
        {"amount": "1", "currency": "US"},
        {"amount": "1", "currency": "USD", "valid_from": "2026-02-01", "valid_to": "2026-01-01"},
        {"amount": "1", "currency": "USD", "source": "credit_insurer"},
    ],
)
def test_credit_limit_create_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CreditLimitCreate.model_validate(body)


def test_credit_limit_amounts_are_exact() -> None:
    limit = CreditLimitCreate.model_validate({"amount": "125000.5", "currency": "eur"})
    assert str(limit.amount) == "125000.5"
    assert limit.currency == "EUR"
    with pytest.raises(ValidationError):
        CreditLimitUpdate.model_validate({})
    with pytest.raises(ValidationError):
        CreditLimitUpdate.model_validate({"amount": None})


def test_kyc_schemas() -> None:
    with pytest.raises(ValidationError):
        KycDocumentCreate.model_validate(
            {"kind": "bank_letter", "issued_on": "2026-02-01", "expires_on": "2026-01-01"}
        )
    with pytest.raises(ValidationError):
        KycDocumentCreate.model_validate({"kind": "passport"})
    with pytest.raises(ValidationError):
        KycDocumentUpdate.model_validate({})
    assert (
        KycDocumentCreate.model_validate({"kind": "other", "issuing_country": "de"}).issuing_country
        == "DE"
    )


def test_merge_request() -> None:
    target = uuid.uuid4()
    body = MergeRequest.model_validate(
        {"into_party_id": str(target), "fields": {"website": "source"}}
    )
    assert body.reverify_bank_accounts is False
    with pytest.raises(ValidationError):
        MergeRequest.model_validate({"into_party_id": str(target), "fields": {"website": "both"}})
