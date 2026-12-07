"""Workspace AI limits (ADR 0210 §5.2-5.3): read, and save with a version check, audit and event.

Reading creates the row with the defaults when the workspace has none yet (not a user change: no
audit row, no event). Enforcing the limits is the autonomy gate's job, not this service's.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core import copy
from app.core.constants import AuditAction
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.ai_workspace_settings import AIWorkspaceSettings
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.schemas.ai_settings import AIWorkspaceSettingsRead, AIWorkspaceSettingsUpdate

SUBJECT = "ai_workspace_settings"
_SCALE = Decimal("0.0001")
FIELDS = ("daily_auto_cap", "anomaly_hold", "digest", "desk_case_budget_usd")


def _plain(value: Any) -> Any:
    """Audit values: money as a string, the rest as stored."""
    return f"{value.quantize(_SCALE):f}" if isinstance(value, Decimal) else value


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
        changes: dict[str, object] = {}
        for field in FIELDS:
            before = getattr(row, field)
            after = getattr(data, field)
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
