"""Platform operators and the regulatory-watch global tables (#168, ADR 0269).

The only module besides `app.models` that touches these tables. Use it in a `system_session`:
the tables are global (no RLS), and nothing here deletes a row (the app role has no DELETE).
`ops_audit` is append-only: this repository only inserts and reads it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.platform_ops import OpsAudit, PlatformOperator
from app.models.user import User
from app.repositories.base import BaseRepository

ACTIVE_OPERATOR_INDEX = "uq_platform_operators_active"


class DuplicateOperatorError(Exception):
    """The person already has an active operator row (a concurrent grant won)."""


class PlatformOpsRepository(BaseRepository[PlatformOperator]):
    model = PlatformOperator

    async def active_operator(self, user_id: uuid.UUID) -> PlatformOperator | None:
        stmt = select(PlatformOperator).where(
            PlatformOperator.user_id == user_id, PlatformOperator.revoked_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def active_operator_for_update(self, user_id: uuid.UUID) -> PlatformOperator | None:
        stmt = (
            select(PlatformOperator)
            .where(PlatformOperator.user_id == user_id, PlatformOperator.revoked_at.is_(None))
            .with_for_update()
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def operator_by_email(self, email: str) -> PlatformOperator | None:
        """The active operator row of the user with this email, if any."""
        stmt = (
            select(PlatformOperator)
            .join(User, User.id == PlatformOperator.user_id)
            .where(User.email == email.strip().lower(), PlatformOperator.revoked_at.is_(None))
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def grant(
        self,
        *,
        user_id: uuid.UUID,
        role: str,
        added_by: uuid.UUID | None,
        note: str | None,
    ) -> PlatformOperator:
        """Raises `DuplicateOperatorError` when a concurrent grant made them an operator first
        (`uq_platform_operators_active`); the transaction must then end."""
        row = PlatformOperator(user_id=user_id, role=role, added_by=added_by, note=note)
        self.db.add(row)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            if ACTIVE_OPERATOR_INDEX in str(exc.orig):
                raise DuplicateOperatorError from exc
            raise
        await self.db.refresh(row)
        return row

    async def revoke(
        self, row: PlatformOperator, *, revoked_by: uuid.UUID | None, at: datetime
    ) -> PlatformOperator:
        row.revoked_by = revoked_by
        row.revoked_at = at
        await self.db.flush()
        return row

    async def add_audit(
        self,
        *,
        actor_user_id: uuid.UUID | None,
        actor_label: str,
        action: str,
        target_type: str,
        target_id: str,
        details: Mapping[str, Any],
        request_id: str | None,
        at: datetime,
    ) -> OpsAudit:
        row = OpsAudit(
            at=at,
            actor_user_id=actor_user_id,
            actor_label=actor_label,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=dict(details),
            request_id=request_id,
        )
        self.db.add(row)
        await self.db.flush()
        return row

    async def audit_for(self, target_type: str, target_id: str) -> list[OpsAudit]:
        stmt = (
            select(OpsAudit)
            .where(OpsAudit.target_type == target_type, OpsAudit.target_id == target_id)
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def list_operators(
        self, *, include_revoked: bool = False
    ) -> list[tuple[PlatformOperator, User]]:
        stmt = select(PlatformOperator, User).join(User, User.id == PlatformOperator.user_id)
        if not include_revoked:
            stmt = stmt.where(PlatformOperator.revoked_at.is_(None))
        stmt = stmt.order_by(PlatformOperator.added_at, PlatformOperator.id)
        return [(o, u) for o, u in (await self.db.execute(stmt)).tuples()]
