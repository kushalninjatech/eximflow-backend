"""Request validation for GET/PUT /ai/settings (no database)."""

from __future__ import annotations

from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.models.ai_workspace_settings import DIGEST_SCHEDULES
from app.schemas.ai_settings import AIWorkspaceSettingsUpdate

GOOD: dict[str, Any] = {
    "daily_auto_cap": 40,
    "anomaly_hold": True,
    "digest": "weekly",
    "desk_case_budget_usd": "8.00",
}


def test_valid_body_parses() -> None:
    body = AIWorkspaceSettingsUpdate.model_validate(GOOD)
    assert str(body.desk_case_budget_usd) == "8.00"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("daily_auto_cap", 0),
        ("daily_auto_cap", 1001),
        ("desk_case_budget_usd", "0.49"),
        ("desk_case_budget_usd", "100.01"),
        ("desk_case_budget_usd", "1.234"),
        ("desk_case_budget_usd", 8.5),
        ("digest", "hourly"),
        ("anomaly_hold", "maybe"),
    ],
)
def test_ac3_update_rejects_out_of_range(field: str, value: object) -> None:
    with pytest.raises(ValidationError) as err:
        AIWorkspaceSettingsUpdate.model_validate({**GOOD, field: value})
    assert [e["loc"] for e in err.value.errors()] == [(field,)]


def test_ac3_unknown_field_rejected() -> None:
    with pytest.raises(ValidationError) as err:
        AIWorkspaceSettingsUpdate.model_validate({**GOOD, "extra": 1})
    assert err.value.errors()[0]["loc"] == ("extra",)


def test_ac3_missing_field_rejected() -> None:
    body = {k: v for k, v in GOOD.items() if k != "digest"}
    with pytest.raises(ValidationError):
        AIWorkspaceSettingsUpdate.model_validate(body)


def test_ac3_digest_values_match_model() -> None:
    literal = AIWorkspaceSettingsUpdate.model_fields["digest"].annotation
    assert get_args(literal) == DIGEST_SCHEDULES
