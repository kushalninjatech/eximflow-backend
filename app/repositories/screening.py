"""Sign-up screening log (global, append-only; ADR 0120) and the tenant fields screening reads."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.constants import TenantStatus
from app.core.setup_constants import ScreeningDecision
from app.models.screening import SignupScreening
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


class SignupScreeningRepository(BaseRepository[SignupScreening]):
    model = SignupScreening

    async def refused_org(self, external_org_id: str) -> SignupScreening | None:
        """The latest refusal of an auth-provider organization, if it was refused."""
        stmt = (
            select(SignupScreening)
            .where(
                SignupScreening.external_org_id == external_org_id,
                SignupScreening.decision == ScreeningDecision.REFUSED.value,
            )
            .order_by(SignupScreening.created_at.desc(), SignupScreening.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_workspace(self, workspace_id: uuid.UUID) -> list[SignupScreening]:
        stmt = (
            select(SignupScreening)
            .where(SignupScreening.workspace_id == workspace_id)
            .order_by(SignupScreening.created_at, SignupScreening.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def live_tenants(self) -> list[Tenant]:
        """Every workspace that isn't deleted, for the daily re-screen (global table). Never the
        platform system workspace (#168, ADR 0269): it is EximFlow's own and is never flagged."""
        stmt = (
            select(Tenant)
            .where(Tenant.status != TenantStatus.DELETED.value, Tenant.is_platform.is_(False))
            .order_by(Tenant.id)
        )
        return list((await self.db.execute(stmt)).scalars())
