"""Recheck every party's tax ids against today's country packs and store their statuses
(ADR 0119 §1). Ids that fail are flagged `invalid`, never rejected or changed. Run with the app
role; each tenant's parties in batches, each batch in its own RLS transaction. Idempotent.

uv run python scripts/recheck_tax_ids.py            # every tenant
uv run python scripts/recheck_tax_ids.py <tenant>   # one tenant
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from sqlalchemy import select

from app.db.session import SessionFactory, SessionMaker, system_session
from app.models.tenant import Tenant
from app.services.tax_id_review_service import recheck_tenant


async def main(only: str | None = None, sessions: SessionMaker = SessionFactory) -> None:
    async with system_session(sessions) as s:
        tenants = list((await s.execute(select(Tenant.id).order_by(Tenant.id))).scalars())
    if only is not None:
        tenants = [t for t in tenants if t == uuid.UUID(only)]
    for tenant_id in tenants:
        report = await recheck_tenant(tenant_id, sessions)
        print(
            f"{tenant_id}: {report.checked} parties checked, {report.changed} updated, "
            f"{report.flagged} with an invalid tax id"
        )


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
