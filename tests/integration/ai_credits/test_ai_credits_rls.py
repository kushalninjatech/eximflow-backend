"""Tenant isolation of AI credits (ADR 0702): another workspace sees none of the accounts,
entries or requests, and its ledger never touches this workspace's balance."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select, text

from app.core.ai_credits import request_reference
from app.core.ai_usage import Meter
from app.db.session import tenant_session
from app.models.ai_credits import AICreditAccount, AICreditEntry, AICreditRequest
from app.repositories.ai_credits import AICreditRepository
from tests.integration.ai_credits.support import account, balance, entries, grant, sys_ctx
from tests.integration.ai_usage.support import events, new_key, record
from tests.integration.conftest import Workspace

D = Decimal
PAGES = Meter.DOCUMENT_PAGES_READ


async def _add_request(ws: Workspace) -> uuid.UUID:
    rid = uuid.uuid4()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            AICreditRequest(
                id=rid,
                tenant_id=ws.tenant_id,
                reference=request_reference(rid),
                reason="Synthetic: need more credits",
                balance_at_request=D(0),
            )
        )
    return rid


async def test_tenant_b_sees_no_rows_of_a(ws: Workspace, other_ws: Workspace) -> None:
    await grant(ws, 100)
    await record(ws, PAGES, 2, new_key(PAGES))
    await _add_request(ws)
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        for model in (AICreditAccount, AICreditEntry, AICreditRequest):
            assert (await s.execute(select(model))).scalars().all() == [], model
        repo = AICreditRepository(s)
        assert await repo.account() is None
        assert not await repo.exhausted()
        # Writing a row for A from B's session is refused by the policy.
        try:
            async with s.begin_nested():
                await s.execute(
                    text(
                        "INSERT INTO ai_credit_accounts (id, tenant_id, cycle_started_at)"
                        " VALUES (:id, :t, now())"
                    ),
                    {"id": uuid.uuid4(), "t": ws.tenant_id},
                )
            refused = False
        except Exception as exc:  # noqa: BLE001 - asserting the database refused it
            refused = "row-level security" in str(exc)
        assert refused
    # A's own view is intact.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert len((await s.execute(select(AICreditRequest))).scalars().all()) == 1


async def test_debit_only_touches_own_account(ws: Workspace, other_ws: Workspace) -> None:
    await grant(ws, 100)
    a_account = await account(ws)
    assert a_account is not None
    # B has no account: its usage is not metered and never reaches A's balance.
    recorded = await record(other_ws, PAGES, 5, new_key(PAGES))
    assert recorded.credits == D(0)
    assert len(await events(other_ws, PAGES)) == 1
    assert await balance(ws) == D(100)
    assert await account(other_ws) is None
    # With accounts on both sides, each debit lands on its own workspace.
    await grant(other_ws, 50)
    await record(other_ws, PAGES, 3, new_key(PAGES))
    await record(ws, PAGES, 1, new_key(PAGES))
    assert await balance(ws) == D(99)
    assert await balance(other_ws) == D(47)
    assert all(e.tenant_id == ws.tenant_id for e in await entries(ws))
    assert all(e.tenant_id == other_ws.tenant_id for e in await entries(other_ws))
    b_account = await account(other_ws)
    assert b_account is not None
    assert b_account.id != a_account.id
