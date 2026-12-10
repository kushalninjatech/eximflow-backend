"""Set a workspace's seat cap straight in its own database (#809), for tests that are not about
`/ops/v1` and run on the shared stack."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.core.usage_limits import SEATS, LimitMode, UsageLimit
from app.db.session import SessionMaker, tenant_session
from app.repositories.usage_limits import UsageLimitRepository


async def set_seat_cap(
    sessions: SessionMaker, tenant_id: uuid.UUID, limit: int, mode: LimitMode
) -> None:
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        await UsageLimitRepository(s).upsert(
            tenant_id, SEATS, UsageLimit(Decimal(limit), mode), "seat test", None
        )
