"""Encrypt bank details stored before field encryption, or re-wrap them after a key rotation
(ADR 0067). Run with the app role; each tenant in its own RLS transaction.

uv run python scripts/reencrypt_fields.py            # every tenant
uv run python scripts/reencrypt_fields.py <tenant>   # one tenant
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from sqlalchemy import select

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, system_session, tenant_session
from app.models.tenant import Tenant
from app.repositories.field_encryption import reencrypt_tenant


async def main(only: str | None = None) -> None:
    async with system_session(SessionFactory) as s:
        tenants = list((await s.execute(select(Tenant.id))).scalars())
    if only is not None:
        tenants = [t for t in tenants if t == uuid.UUID(only)]
    for tenant_id in tenants:
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, SessionFactory) as session:
            touched = await reencrypt_tenant(session)
        print(f"{tenant_id}: {touched} rows re-encrypted")


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:2]))
