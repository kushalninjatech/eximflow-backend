"""Drafting and follow-up request schemas."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.schemas.compose import DocumentTemplateCreate, GenerateRequest
from app.schemas.follow_up import SnoozeRequest, StopRequest


def test_generate_needs_exactly_one_subject() -> None:
    sid = uuid.uuid4()
    assert (
        GenerateRequest.model_validate({"type": "CI", "shipment_id": str(sid)}).shipment_id == sid
    )
    for body in (
        {"type": "CI"},
        {"type": "CI", "shipment_id": str(sid), "sales_order_id": str(sid)},
    ):
        with pytest.raises(ValidationError):
            GenerateRequest.model_validate(body)


@pytest.mark.parametrize(
    ("field", "value"),
    [("variant", "Has Space"), ("variant", "-x"), ("locale", "english"), ("locale", "EN")],
)
def test_template_keys_are_validated(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        DocumentTemplateCreate.model_validate(
            {"document_type_code": "CI", "name": "n", "source": "x", field: value}
        )


def test_template_defaults() -> None:
    t = DocumentTemplateCreate.model_validate(
        {"document_type_code": "PL", "name": " n ", "source": "x"}
    )
    assert (t.variant, t.locale, t.name, t.is_default, t.is_active) == (
        "standard",
        "en",
        "n",
        False,
        True,
    )
    with pytest.raises(ValidationError):
        DocumentTemplateCreate.model_validate(
            {"document_type_code": "PL", "name": "n", "source": "x", "letterhead_lines": ["a"] * 9}
        )
    with pytest.raises(ValidationError):
        DocumentTemplateCreate.model_validate(
            {"document_type_code": "BL", "name": "n", "source": "x"}
        )


def test_snooze_takes_one_of_until_or_hours() -> None:
    assert SnoozeRequest.model_validate({"hours": 3}).hours == 3
    assert SnoozeRequest.model_validate({"until": "2031-01-01T00:00:00Z"}).until is not None
    for body in (
        {},
        {"hours": 1, "until": "2031-01-01T00:00:00Z"},
        {"until": "2031-01-01T00:00:00"},
    ):
        with pytest.raises(ValidationError):
            SnoozeRequest.model_validate(body)
    with pytest.raises(ValidationError):
        StopRequest.model_validate({"reason": "   "})
