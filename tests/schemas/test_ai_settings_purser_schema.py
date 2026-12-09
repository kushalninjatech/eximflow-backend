"""#655 AC3: request validation of the two Purser role fields (no database)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.constants import Role
from app.schemas.ai_settings import AIWorkspaceSettingsUpdate

GOOD: dict[str, Any] = {
    "daily_auto_cap": 40,
    "anomaly_hold": True,
    "digest": "weekly",
    "desk_case_budget_usd": "8.00",
}


def test_omitted_fields_are_not_set() -> None:
    body = AIWorkspaceSettingsUpdate.model_validate(GOOD)
    assert "purser_roles" not in body.model_fields_set
    assert "purser_custom_role_ids" not in body.model_fields_set
    sent = AIWorkspaceSettingsUpdate.model_validate({**GOOD, "purser_roles": None})
    assert "purser_roles" in sent.model_fields_set


def test_ops_alias_parses() -> None:
    body = AIWorkspaceSettingsUpdate.model_validate({**GOOD, "purser_roles": ["ops", "sales"]})
    assert body.purser_roles == [Role.OPERATIONS, Role.SALES]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("purser_roles", ["boss"]),
        ("purser_roles", ["owner"] * 8),
        ("purser_custom_role_ids", [str(uuid.uuid4()) for _ in range(51)]),
        ("purser_custom_role_ids", ["not-a-uuid"]),
    ],
)
def test_bad_role_and_lengths_rejected(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        AIWorkspaceSettingsUpdate.model_validate({**GOOD, field: value})
