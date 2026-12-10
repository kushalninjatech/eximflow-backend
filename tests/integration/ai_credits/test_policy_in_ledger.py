"""The credit policy drives the ledger's low line (#741, ADR 0760): a workspace's override moves
its `ai_credits.low` notice and `credit_state`; a workspace on the defaults keeps 20%."""

from __future__ import annotations

from decimal import Decimal

from app.core.ai_credits import CreditState
from app.core.ai_usage import Meter
from app.db.session import tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from app.repositories.ai_credits import AICreditRepository
from app.services.ai_credit_policy_service import load_effective_policy
from tests.integration.ai_credits.support import credit_events, grant, sys_ctx
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace

D = Decimal
RECORDS = Meter.AI_MANAGED_RECORDS  # 10 credits each


async def _override_low(ws: Workspace, ratio: str) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await AICreditPolicyRepository(s).upsert(
            AICreditPolicyOverride(tenant_id=ws.tenant_id, low_ratio=D(ratio))
        )


async def _low_events(ws: Workspace) -> list[str]:
    return [e.type for e in await credit_events(ws) if e.type == "ai_credits.low"]


async def _state(ws: Workspace) -> CreditState:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        policy = await load_effective_policy(s)
        state, _ = await AICreditRepository(s).state(low_ratio=policy.low_ratio)
        return state


async def test_override_low_line_drives_notice(ws: Workspace, other_ws: Workspace) -> None:
    await _override_low(ws, "0.5")
    await grant(ws, 100)
    await grant(other_ws, 100)
    await record(ws, RECORDS, 4, new_key(RECORDS))  # 60 left: above both lines
    assert await _low_events(ws) == []
    assert await _state(ws) is CreditState.OK
    await record(ws, RECORDS, 1, new_key(RECORDS))  # 50 left: on the workspace's 50% line
    await record(other_ws, RECORDS, 5, new_key(RECORDS))  # 50 left: above the default 20%
    assert await _low_events(ws) == ["ai_credits.low"]
    assert await _low_events(other_ws) == []
    assert await _state(ws) is CreditState.LOW
    assert await _state(other_ws) is CreditState.OK
    (event,) = [e for e in await credit_events(ws) if e.type == "ai_credits.low"]
    assert (event.payload["balance"], event.payload["percent_left"]) == ("50", 50)
    # Once per cycle.
    await record(ws, RECORDS, 1, new_key(RECORDS))
    assert await _low_events(ws) == ["ai_credits.low"]


async def test_default_low_line_unchanged(ws: Workspace) -> None:
    # No platform setting, no override: exactly ADR 0702's 20%.
    await grant(ws, 100)
    await record(ws, RECORDS, 7, new_key(RECORDS))  # 30 left
    assert await _low_events(ws) == []
    assert await _state(ws) is CreditState.OK
    await record(ws, RECORDS, 1, new_key(RECORDS))  # 20 left
    assert await _low_events(ws) == ["ai_credits.low"]
    assert await _state(ws) is CreditState.LOW
    # The repository's default line is the same 20%.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        state, _ = await AICreditRepository(s).state()
    assert state is CreditState.LOW
