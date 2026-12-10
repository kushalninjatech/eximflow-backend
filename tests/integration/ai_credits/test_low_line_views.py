"""The customer status, the /ops account view and the insights snapshot read the workspace's
effective low line (#795, follow-up to #741), not a hard-coded 20%."""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal

import httpx
import pytest

from app.core import clock
from app.core.ai_usage import Meter
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session, tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.models.ops_insights import OpsWorkspaceStat
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from app.services.ops_insights_service import OpsInsightsService
from tests.integration.ai_credits.support import grant, sys_ctx
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory

pytestmark = pytest.mark.asyncio

D = Decimal
RECORDS = Meter.AI_MANAGED_RECORDS  # 10 credits each


async def _at_forty_percent(ws: Workspace, *, override: str | None) -> None:
    """A 100-credit grant with 60 spent: 40% left; optionally a workspace low line."""
    if override is not None:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            await AICreditPolicyRepository(s).upsert(
                AICreditPolicyOverride(tenant_id=ws.tenant_id, low_ratio=D(override))
            )
    await grant(ws, 100)
    await record(ws, RECORDS, 6, new_key(RECORDS))


async def _customer_state(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.get("/api/v1/billing/credits/status", headers=ws.headers())
    assert r.status_code == 200, r.text
    return str(r.json()["state"])


async def _overview_state(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.get("/api/v1/billing/credits", headers=ws.headers())
    assert r.status_code == 200, r.text
    return str(r.json()["state"])


async def _ops_state(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> str:
    reviewer = await make_person(OperatorRole.REVIEWER)
    r = await client.get(
        f"/ops/v1/workspaces/{ws.tenant_id}/credits", headers=reviewer.headers(staff_org)
    )
    assert r.status_code == 200, r.text
    return str(r.json()["state"])


async def _insights_state(ws: Workspace) -> str:
    day = clock.now().astimezone(UTC).date()
    assert await OpsInsightsService(ws.sessions).collect_tenant(sys_ctx(ws), day) is True
    async with system_session(ws.sessions) as s:
        row = await s.get(OpsWorkspaceStat, (ws.tenant_id, day))
    assert row is not None
    return row.credit_state


async def test_customer_status_uses_override(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _at_forty_percent(ws, override="0.5")
    assert await _customer_state(client, ws) == "low"
    assert await _overview_state(client, ws) == "low"


async def test_customer_status_default_line(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _at_forty_percent(ws, override=None)
    assert await _customer_state(client, ws) == "ok"
    assert await _overview_state(client, ws) == "ok"


async def test_ops_account_uses_override(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    await _at_forty_percent(ws, override="0.5")
    assert await _ops_state(client, ws, staff_org, make_person) == "low"


async def test_ops_account_default_line(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    await _at_forty_percent(ws, override=None)
    assert await _ops_state(client, ws, staff_org, make_person) == "ok"


async def test_insights_snapshot_uses_override(ws: Workspace) -> None:
    await _at_forty_percent(ws, override="0.5")
    assert await _insights_state(ws) == "low"


async def test_insights_snapshot_default_line(ws: Workspace) -> None:
    await _at_forty_percent(ws, override=None)
    assert await _insights_state(ws) == "ok"
