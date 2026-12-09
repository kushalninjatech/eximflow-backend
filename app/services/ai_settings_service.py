"""Workspace AI limits (ADR 0210 §5.2-5.3): read, and save with a version check, audit and event.

Reading creates the row with the defaults when the workspace has none yet (not a user change: no
audit row, no event). Enforcing the limits is the autonomy gate's job, not this service's.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from app.core import copy
from app.core.constants import AuditAction, Role
from app.core.exceptions import UnprocessableError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.ai_workspace_settings import AIWorkspaceSettings
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.schemas.ai_settings import AIWorkspaceSettingsRead, AIWorkspaceSettingsUpdate
from app.schemas.auth import CurrentUser

SUBJECT = "ai_workspace_settings"
_SCALE = Decimal("0.0001")
FIELDS = (
    "daily_auto_cap",
    "anomaly_hold",
    "digest",
    "desk_case_budget_usd",
    "purser_roles",
    "purser_custom_role_ids",
)
_OPTIONAL = ("purser_roles", "purser_custom_role_ids")
_ROLE_ORDER = list(dict.fromkeys(Role))  # declaration order, alias dropped


def purser_allowed(row: AIWorkspaceSettings | None, user: CurrentUser) -> bool:
    """#655: may this member use Purser? Unrestricted unless the workspace listed roles."""
    if row is None or row.purser_roles is None:
        return True
    if user.role == Role.OWNER:
        return True
    if user.custom_role_id is not None:
        return user.custom_role_id in row.purser_custom_role_ids
    return user.role.value in row.purser_roles


def _normalise_roles(roles: list[Role]) -> list[str]:
    """Owner always included, de-duplicated, in `Role` declaration order."""
    wanted = set(roles) | {Role.OWNER}
    return [r.value for r in _ROLE_ORDER if r in wanted]


def _plain(value: Any) -> Any:
    """Audit values: money and ids as strings, the rest as stored."""
    if isinstance(value, Decimal):
        return f"{value.quantize(_SCALE):f}"
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


class AISettingsService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: AIWorkspaceSettingsRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._audit = audit
        self._events = events

    async def _read(self, row: AIWorkspaceSettings) -> AIWorkspaceSettingsRead:
        await self._repo.flush()
        await self._repo.refresh(row)
        return AIWorkspaceSettingsRead.model_validate(row)

    async def get(self) -> AIWorkspaceSettingsRead:
        row = await self._repo.current()
        if row is None:
            row = await self._repo.get_or_create_locked(
                tenant_id=self._ctx.tenant_id, actor_id=None
            )
        return await self._read(row)

    async def update(
        self, data: AIWorkspaceSettingsUpdate, *, expected_version: int
    ) -> AIWorkspaceSettingsRead:
        row = await self._repo.get_or_create_locked(
            tenant_id=self._ctx.tenant_id, actor_id=self._ctx.actor_id
        )
        ensure_version(expected_version, row.version)
        values: dict[str, Any] = {f: getattr(data, f) for f in FIELDS if f not in _OPTIONAL}
        if "purser_roles" in data.model_fields_set:
            roles = data.purser_roles
            values["purser_roles"] = None if roles is None else _normalise_roles(roles)
        if "purser_custom_role_ids" in data.model_fields_set:
            ids = list(dict.fromkeys(data.purser_custom_role_ids or []))
            found = await self._repo.existing_custom_role_ids(ids)
            missing = [i for i in ids if i not in found]
            if missing:
                raise UnprocessableError(
                    copy.AI_SETTINGS_CUSTOM_ROLE_NOT_FOUND,
                    details={
                        "code": "custom_role_not_found",
                        "ids": [str(i) for i in missing],
                    },
                )
            values["purser_custom_role_ids"] = ids
        changes: dict[str, object] = {}
        for field, after in values.items():
            before = getattr(row, field)
            if before != after:
                changes[field] = {"from": _plain(before), "to": _plain(after)}
            setattr(row, field, after)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        result = await self._read(row)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE.value,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=copy.AI_SETTINGS_UPDATED,
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="ai_settings.updated",
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={"version": row.version, "changed": sorted(changes)},
        )
        return result
