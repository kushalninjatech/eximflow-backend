"""Tenant isolation for approvals, autonomy_policies and feedback: another tenant can neither read
nor write these rows, and with no tenant set nothing is visible (ADR 0006)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval, AutonomyPolicy, Feedback
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest
from app.services.approval_service import ApprovalService
from tests.integration.approvals.conftest import (
    actor,
    human_ctx,
    make_recipient,
    proposal,
    propose,
)
from tests.integration.conftest import Workspace

MODELS = [Approval, AutonomyPolicy, Feedback]


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@pytest.fixture
async def seeded(ws: Workspace) -> Workspace:
    """One row in each table for `ws`: an approved message (approval, policy stats, feedback)."""
    r = await make_recipient(ws)
    a = (await propose(ws, proposal(r))).approval
    owner = await actor(ws)
    hctx = human_ctx(ws, owner)
    async with tenant_session(hctx, ws.sessions) as s:
        await ApprovalService(hctx, ApprovalRepositories.on(s)).approve(
            a.id, ApproveRequest(), owner
        )
    return ws


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__tablename__)
async def test_other_tenant_sees_none_of_the_rows(
    seeded: Workspace, other_ws: Workspace, model: type[Approval | AutonomyPolicy | Feedback]
) -> None:
    async with tenant_session(ctx(seeded), seeded.sessions) as s:
        mine = (await s.execute(select(func.count()).select_from(model))).scalar_one()
    assert mine >= 1
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(select(func.count()).select_from(model))).scalar_one()
        changed = await s.execute(
            update(model).where(model.tenant_id == seeded.tenant_id).values(updated_at=func.now())
        )
    assert theirs == 0
    assert getattr(changed, "rowcount", 0) == 0


@pytest.mark.parametrize("table", ["approvals", "autonomy_policies", "feedback"])
async def test_no_tenant_no_rows(seeded: Workspace, app_engine: AsyncEngine, table: str) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_cannot_write_rows_for_another_tenant(ws: Workspace, other_ws: Workspace) -> None:
    async def insert_as_other(row: object) -> None:
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            s.add(row)
            await s.flush()

    with pytest.raises(DBAPIError):
        await insert_as_other(
            Feedback(
                tenant_id=ws.tenant_id,
                subject_type="approval",
                subject_id=ws.tenant_id,
                kind="thumbs_up",
            )
        )
    with pytest.raises(DBAPIError):
        await insert_as_other(
            AutonomyPolicy(
                tenant_id=ws.tenant_id,
                automation="follow_ups",
                action_type="send_reminder",
                recipient_class="supplier",
                level="always_ask",
            )
        )


async def test_other_tenant_cannot_decide_or_read_an_approval(
    ws: Workspace, other_ws: Workspace
) -> None:
    from app.core.exceptions import NotFoundError

    r = await make_recipient(ws)
    a = (await propose(ws, proposal(r))).approval
    intruder = await actor(other_ws)
    hctx = human_ctx(other_ws, intruder)
    async with tenant_session(hctx, other_ws.sessions) as s:
        service = ApprovalService(hctx, ApprovalRepositories.on(s))
        with pytest.raises(NotFoundError):
            await service.get(a.id)
        with pytest.raises(NotFoundError):
            await service.approve(a.id, ApproveRequest(), intruder)
