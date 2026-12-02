"""Tenant isolation for the AI usage tables (ADR 0214, hard rule 1): a workspace never reads or
writes another's events, months or allowances, partitions included; forced RLS and the policy are
also checked for every table by `test_rls_all_tables`."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.core.ai_usage import Meter
from app.db.session import tenant_session
from app.models.ai_usage import AIUsageAllowance, AIUsageEvent, AIUsageMonthly
from tests.integration.ai_usage.support import at, new_key, record, set_allowance, sql, sys_ctx
from tests.integration.conftest import Workspace

MODELS = (AIUsageEvent, AIUsageMonthly, AIUsageAllowance)


async def counts(ws: Workspace) -> dict[str, int]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return {
            m.__tablename__: int(await s.scalar(select(func.count()).select_from(m)) or 0)
            for m in MODELS
        }


async def test_each_workspace_sees_only_its_own_usage(ws: Workspace, other_ws: Workspace) -> None:
    await set_allowance(ws, Meter.DOCUMENT_PAGES_READ, 10)
    await record(ws, Meter.DOCUMENT_PAGES_READ, 2, new_key(Meter.DOCUMENT_PAGES_READ))
    await record(
        ws,
        Meter.DOCUMENT_PAGES_READ,
        1,
        new_key(Meter.DOCUMENT_PAGES_READ),
        occurred_at=at(2027, 6, 1),
    )
    assert await counts(ws) == {
        "ai_usage_events": 2,
        "ai_usage_monthly": 2,
        "ai_usage_allowances": 1,
    }
    assert await counts(other_ws) == {
        "ai_usage_events": 0,
        "ai_usage_monthly": 0,
        "ai_usage_allowances": 0,
    }
    # The app role has no grants on partitions: only the parent, whose policy applies.
    with pytest.raises(DBAPIError, match="permission denied"):
        await sql(other_ws, "SELECT count(*) FROM ai_usage_events_p202706")


async def test_the_same_key_in_two_workspaces_counts_in_each(
    ws: Workspace, other_ws: Workspace
) -> None:
    key = new_key(Meter.MESSAGES_ANALYSED)
    assert not (await record(ws, Meter.MESSAGES_ANALYSED, 1, key)).duplicate
    assert not (await record(other_ws, Meter.MESSAGES_ANALYSED, 1, key)).duplicate


@pytest.mark.parametrize("model", MODELS)
async def test_writing_a_row_for_another_workspace_is_refused(
    ws: Workspace, other_ws: Workspace, model: type
) -> None:
    rows: dict[type, object] = {
        AIUsageEvent: AIUsageEvent(
            tenant_id=other_ws.tenant_id,
            occurred_at=at(2027, 1, 5),
            period=date(2027, 1, 1),
            meter="ai_drafts",
            unit="draft",
            quantity=Decimal(1),
            idempotency_key=f"ai_drafts:{uuid.uuid4()}",
            actor_type="system",
        ),
        AIUsageMonthly: AIUsageMonthly(
            tenant_id=other_ws.tenant_id, period=date(2027, 1, 1), meter="ai_drafts"
        ),
        AIUsageAllowance: AIUsageAllowance(tenant_id=other_ws.tenant_id, meter="ai_drafts"),
    }

    async def write() -> None:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            s.add(rows[model])
            await s.flush()

    with pytest.raises(DBAPIError, match="row-level security"):
        await write()


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "INSERT INTO ai_usage_events (id, occurred_at, tenant_id, period, meter, unit, quantity,"
            " idempotency_key, actor_type) VALUES (gen_random_uuid(), now(), :t, '2027-01-01',"
            " 'ai_drafts', 'draft', 0, 'ai_drafts:x', 'system')",
            "quantity_positive",
        ),
        (
            "INSERT INTO ai_usage_events (id, occurred_at, tenant_id, period, meter, unit, quantity,"
            " idempotency_key, actor_type) VALUES (gen_random_uuid(), now(), :t, '2027-01-02',"
            " 'ai_drafts', 'draft', 1, 'ai_drafts:x', 'system')",
            "period_first_day",
        ),
        (
            "INSERT INTO ai_usage_events (id, occurred_at, tenant_id, period, meter, unit, quantity,"
            " overage_quantity, idempotency_key, actor_type) VALUES (gen_random_uuid(), now(), :t,"
            " '2027-01-01', 'ai_drafts', 'draft', 1, 2, 'ai_drafts:x', 'system')",
            "overage_valid",
        ),
        (
            "INSERT INTO ai_usage_allowances (id, tenant_id, meter, included_quantity, behaviour)"
            " VALUES (gen_random_uuid(), :t, 'coffee', 1, 'pause')",
            "meter_valid",
        ),
        (
            "INSERT INTO ai_usage_allowances (id, tenant_id, meter, included_quantity, behaviour)"
            " VALUES (gen_random_uuid(), :t, 'ai_drafts', -1, 'pause')",
            "included_not_negative",
        ),
        (
            "INSERT INTO ai_usage_allowances (id, tenant_id, meter, included_quantity, behaviour)"
            " VALUES (gen_random_uuid(), :t, 'ai_drafts', 1, 'sometimes')",
            "behaviour_valid",
        ),
    ],
)
async def test_constraints_guard_the_values(ws: Workspace, statement: str, constraint: str) -> None:
    with pytest.raises(DBAPIError, match=constraint):
        await sql(ws, statement, t=ws.tenant_id)


async def test_one_allowance_and_one_month_row_per_meter(ws: Workspace) -> None:
    await set_allowance(ws, Meter.AI_DRAFTS, 1)
    with pytest.raises(DBAPIError, match="uq_ai_usage_allowances_meter"):
        await sql(
            ws,
            "INSERT INTO ai_usage_allowances (id, tenant_id, meter, behaviour)"
            " VALUES (gen_random_uuid(), :t, 'ai_drafts', 'pause')",
            t=ws.tenant_id,
        )
