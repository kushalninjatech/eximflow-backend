"""Request bodies of the onboarding import review (#690)."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.schemas.onboarding_review import (
    MAX_DECIDE_IDS,
    ProposalAccept,
    ProposalDecision,
    ProposalEdit,
    ProposalsDecide,
)


def test_decide_body_limits() -> None:
    ids = [uuid.uuid4() for _ in range(MAX_DECIDE_IDS)]
    ok = ProposalsDecide.model_validate({"decision": "accept", "ids": ids})
    assert ok.decision is ProposalDecision.ACCEPT
    assert len(ok.ids) == 200
    assert ok.as_new is False
    for bad in (
        {"decision": "accept", "ids": [*ids, uuid.uuid4()]},  # 201 ids
        {"decision": "accept", "ids": []},
        {"decision": "reject", "ids": [ids[0], ids[0]]},  # repeated
        {"decision": "merge", "ids": ids[:1]},
        {"decision": "accept", "ids": ids[:1], "extra": True},
    ):
        with pytest.raises(ValidationError):
            ProposalsDecide.model_validate(bad)


def test_edit_and_accept_bodies() -> None:
    edit = ProposalEdit.model_validate({"values": {"city": None, "legal_name": "Northwind"}})
    assert edit.values == {"city": None, "legal_name": "Northwind"}
    # Long values reach the service, which answers `value_too_long`.
    assert ProposalEdit.model_validate({"values": {"notes": "x" * 5000}})
    for bad in (
        {"values": {}},
        {"values": {f"f{n}": "x" for n in range(41)}},
        {"values": {"city": 3}},
        {},
    ):
        with pytest.raises(ValidationError):
            ProposalEdit.model_validate(bad)
    assert ProposalAccept().as_new is False
    with pytest.raises(ValidationError):
        ProposalAccept.model_validate({"as_new": True, "force": True})
