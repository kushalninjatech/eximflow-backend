"""Per-tenant jobs that could suspend or flag a workspace skip the platform system workspace
(#168 review): the daily sign-up re-screen never sees it."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from app.db.session import system_session
from app.repositories.screening import SignupScreeningRepository
from app.services.screening_service import ScreeningService
from tests.integration.conftest import Workspace


async def test_signup_rescreen_skips_the_platform_workspace(
    api_sessions: async_sessionmaker[AsyncSession], ws: Workspace
) -> None:
    async with system_session(api_sessions) as s:
        ids = {t.id for t in await SignupScreeningRepository(s).live_tenants()}
    assert ws.tenant_id in ids
    assert PLATFORM_TENANT_ID not in ids

    report = await ScreeningService(api_sessions).rescreen_all()
    assert PLATFORM_TENANT_ID not in report.flagged
