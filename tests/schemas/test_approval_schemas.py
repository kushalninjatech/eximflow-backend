"""Proposal, decision and policy schemas: shape rules that keep recipients in master data."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.approval_constants import ActionType, AutomationKey
from app.schemas.approval import ApproveRequest, MessageEdits, ProposalCreate, RejectRequest
from app.schemas.automation import PolicyConditions, PolicyWrite, ratio

PARTY, CONTACT = uuid.uuid4(), uuid.uuid4()


def body(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "automation": "follow_ups",
        "action_type": "send_reminder",
        "summary": "SI reminder",
        "channel": "email",
        "recipient_party_id": str(PARTY),
        "recipient_contact_ids": [str(CONTACT)],
        "payload": {"subject": "SI", "body": "Please send the SI."},
        "reasoning": {"trigger": "t", "reasoning": "r", "if_approved": "i"},
    }
    data.update(overrides)
    return data


def test_valid_message_proposal() -> None:
    p = ProposalCreate.model_validate(body(confidence="0.9"))
    assert p.automation is AutomationKey.FOLLOW_UPS
    assert p.confidence == Decimal("0.9")


@pytest.mark.parametrize(
    "overrides",
    [
        {"action_type": "move_money"},  # follow-ups can't propose money movement
        {"channel": None},
        {"channel": "phone"},
        {"recipient_party_id": None},
        {"recipient_contact_ids": []},
        {"recipient_contact_ids": [str(CONTACT), str(CONTACT)]},
        {"payload": {"subject": "no body"}},
        {"payload": {"body": "x", "to": "a@b.example"}},
        {"payload": {"body": "x", "extra": {"Email": "a@b.example"}}},
        {"payload": {"body": "x", "list": [{"phone": "+1"}]}},
        {"payload": {"body": "x", "unexpected": True}},
        {"confidence": "1.5"},
        {"confidence": "-0.1"},
        {"risk_flags": ["Not A Flag"]},
        {"summary": ""},
        {"reasoning": {"trigger": "t"}},
        {"expires_at": "2026-12-01T10:00:00"},  # naive
        {"surprise": 1},
    ],
)
def test_invalid_proposals(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ProposalCreate.model_validate(body(**overrides))


def test_non_message_actions() -> None:
    internal = body(
        automation="document_drafting",
        action_type="finalize_document",
        channel=None,
        recipient_party_id=None,
        recipient_contact_ids=[],
        payload={"document_id": str(uuid.uuid4())},
    )
    assert ProposalCreate.model_validate(internal).action_type is ActionType.FINALIZE_DOCUMENT
    with pytest.raises(ValidationError, match="only messages"):
        ProposalCreate.model_validate({**internal, "recipient_contact_ids": [str(CONTACT)]})
    money = {**internal, "automation": "purser", "action_type": "move_money"}
    with pytest.raises(ValidationError, match="money"):
        ProposalCreate.model_validate(money)
    ok = ProposalCreate.model_validate({**money, "money": {"amount": "10", "currency": "usd"}})
    assert ok.money is not None
    assert ok.money.currency == "USD"


def test_decision_requests_are_strict() -> None:
    assert ApproveRequest().allow_similar is False
    assert ApproveRequest.model_validate({"edits": {"body": "x"}}).edits == MessageEdits(body="x")
    with pytest.raises(ValidationError):
        ApproveRequest.model_validate({"edits": {"recipient_contact_ids": []}})
    with pytest.raises(ValidationError):
        RejectRequest.model_validate({"reason": "   "})
    assert RejectRequest.model_validate({"reason": " late "}).reason == "late"


def test_policy_write_and_conditions() -> None:
    p = PolicyWrite.model_validate(
        {
            "action_type": "send_reminder",
            "recipient_class": "supplier",
            "level": "ask_if_unsure",
            "confidence_threshold": "0.95",
            "conditions": {"party_ids": [str(PARTY), str(PARTY)], "channels": ["email"]},
        }
    )
    assert p.conditions.to_json() == {"channels": ["email"], "party_ids": [str(PARTY)]}
    assert PolicyConditions().to_json() == {}
    with pytest.raises(ValidationError):
        PolicyConditions.model_validate({"currency": "USD"})
    with pytest.raises(ValidationError):
        PolicyWrite.model_validate(
            {"action_type": "x", "recipient_class": "supplier", "level": "always_ask"}
        )


def test_ratio() -> None:
    assert ratio(1, 0) is None
    assert ratio(2, 3) == Decimal("0.6667")
