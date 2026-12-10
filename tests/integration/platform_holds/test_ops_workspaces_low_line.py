"""The operator workspace list and detail read the workspace's effective low line (#795)."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from app.core.ai_usage import Meter
from app.core.platform_ops_constants import OperatorRole
from app.db.session import tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from tests.integration.ai_credits.support import grant
from tests.integration.ai_usage.support import new_key, record, sys_ctx
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory
from tests.integration.platform_holds.ops_workspaces_support import OPS, detail_url, one, row_of

pytestmark = pytest.mark.asyncio

RECORDS = Meter.AI_MANAGED_RECORDS  # 10 credits each


async def test_list_and_detail_use_override_line(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await AICreditPolicyRepository(s).upsert(
            AICreditPolicyOverride(tenant_id=ws.tenant_id, low_ratio=Decimal("0.5"))
        )
    for w in (ws, other_ws):  # 100 granted, 60 spent: 40% left
        await grant(w, 100)
        await record(w, RECORDS, 6, new_key(RECORDS))
    headers = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    rows = await one(await client.get(OPS, headers=headers, params={"limit": 500}))
    found, other = row_of(rows, ws), row_of(rows, other_ws)
    assert found is not None
    assert other is not None
    assert (found["credit_state"], other["credit_state"]) == ("low", "ok")
    d = await one(await client.get(detail_url(ws), headers=headers))
    d_other = await one(await client.get(detail_url(other_ws), headers=headers))
    assert (d["credit_state"], d_other["credit_state"]) == ("low", "ok")
