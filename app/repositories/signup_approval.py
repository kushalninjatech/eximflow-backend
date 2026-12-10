"""The self-service sign-up list for operators (#713, ADR 0705). Global tables only (`tenants`,
`users`, `ops_audit`); used in system sessions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, DateTime, column, or_, select, table
from sqlalchemy.dialects.postgresql import JSONB

from app.core.constants import TenantStatus
from app.core.platform_ops_constants import SIGNUP_DECISION_ACTIONS, PlatformHold
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.base import BaseRepository

# `ops_audit` by name: the table's model is reachable only through `platform_ops` (ADR 0269).
_OPS_AUDIT = table(
    "ops_audit",
    column("at", DateTime),
    column("action"),
    column("target_type"),
    column("target_id"),
    column("details", JSONB),
    column("id"),
)


@dataclass(frozen=True)
class SignupDecision:
    """An approve or decline row of `ops_audit`."""

    at: datetime
    action: str
    details: dict[str, Any]


class SignupRepository(BaseRepository[Tenant]):
    """Workspaces made by `POST /workspaces` (`creation_key` set), never the platform's own."""

    model = Tenant

    async def email_of(self, user_id: uuid.UUID | None) -> str | None:
        if user_id is None:
            return None
        return (await self.db.execute(select(User.email).where(User.id == user_id))).scalar()

    async def signups(
        self, holds: Sequence[PlatformHold | None], *, limit: int
    ) -> list[tuple[Tenant, str | None]]:
        """Newest first, each with its creator's email. `None` in `holds` is the active ones
        (no hold, workspace active); a deleted workspace is never listed."""
        wanted = [h.value for h in holds if h is not None]
        conditions: list[ColumnElement[bool]] = []
        if wanted:
            conditions.append(Tenant.platform_hold.in_(wanted))
        if None in holds:
            conditions.append(
                Tenant.platform_hold.is_(None) & (Tenant.status == TenantStatus.ACTIVE.value)
            )
        if not conditions:
            return []
        stmt = (
            select(Tenant, User.email)
            .outerjoin(User, User.id == Tenant.created_by_user_id)
            .where(
                Tenant.creation_key.is_not(None),
                Tenant.is_platform.is_(False),
                Tenant.status != TenantStatus.DELETED.value,
                or_(*conditions),
            )
            .order_by(Tenant.created_at.desc(), Tenant.id.desc())
            .limit(limit)
        )
        return [(t, e) for t, e in (await self.db.execute(stmt)).tuples()]

    async def signup(self, tenant_id: uuid.UUID) -> tuple[Tenant, str | None] | None:
        stmt = (
            select(Tenant, User.email)
            .outerjoin(User, User.id == Tenant.created_by_user_id)
            .where(
                Tenant.id == tenant_id,
                Tenant.creation_key.is_not(None),
                Tenant.is_platform.is_(False),
                Tenant.status != TenantStatus.DELETED.value,
            )
        )
        row = (await self.db.execute(stmt)).tuples().first()
        return (row[0], row[1]) if row is not None else None

    async def decisions(self, tenant_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, SignupDecision]:
        """The latest approve or decline `ops_audit` row per workspace."""
        if not tenant_ids:
            return {}
        stmt = (
            select(
                _OPS_AUDIT.c.target_id,
                _OPS_AUDIT.c.at,
                _OPS_AUDIT.c.action,
                _OPS_AUDIT.c.details,
            )
            .where(
                _OPS_AUDIT.c.target_type == "workspace",
                _OPS_AUDIT.c.target_id.in_([str(i) for i in tenant_ids]),
                _OPS_AUDIT.c.action.in_(SIGNUP_DECISION_ACTIONS),
            )
            .order_by(_OPS_AUDIT.c.at, _OPS_AUDIT.c.id)
        )
        out: dict[uuid.UUID, SignupDecision] = {}
        for target_id, at, action, details in (await self.db.execute(stmt)).tuples():
            # Later rows replace earlier ones.
            out[uuid.UUID(target_id)] = SignupDecision(at, action, dict(details or {}))
        return out
