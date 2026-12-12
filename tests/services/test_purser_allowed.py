"""#655 AC4: the rule table of `purser_allowed` (no database)."""

from __future__ import annotations

import uuid

import pytest

from app.core.constants import Role
from app.models.ai_workspace_settings import AIWorkspaceSettings
from app.schemas.auth import CurrentUser
from app.services.ai_settings_service import purser_allowed

LISTED = uuid.uuid4()
OTHER = uuid.uuid4()


def user(role: Role, custom: uuid.UUID | None = None) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="m@example.test",
        permissions=frozenset(),
        custom_role_id=custom,
    )


def row(roles: list[str] | None, custom: list[uuid.UUID] | None = None) -> AIWorkspaceSettings:
    return AIWorkspaceSettings(purser_roles=roles, purser_custom_role_ids=custom or [])


@pytest.mark.parametrize(
    ("settings", "member", "allowed"),
    [
        (None, user(Role.VIEWER), True),
        (row(None), user(Role.VIEWER), True),
        (row(None, [LISTED]), user(Role.VIEWER, OTHER), True),
        (row(["owner"]), user(Role.OWNER), True),
        (row(["sales"]), user(Role.OWNER), True),
        (row(["owner", "sales"]), user(Role.SALES), True),
        (row(["owner", "sales"]), user(Role.OPERATIONS), False),
        (row(["owner", "sales"]), user(Role.ADMIN), False),
        (row(["owner", "sales"], [LISTED]), user(Role.OPERATIONS, LISTED), True),
        (row(["owner", "sales"], [LISTED]), user(Role.SALES, OTHER), False),
        (row(["owner", "sales"]), user(Role.SALES, LISTED), False),
        (row(["owner"], [LISTED]), user(Role.VIEWER, LISTED), True),
    ],
)
def test_rule_table(
    settings: AIWorkspaceSettings | None, member: CurrentUser, allowed: bool
) -> None:
    assert purser_allowed(settings, member) is allowed
