"""Shared helpers for shadow mode integration tests (ADR 0212).

The core property every job test proves: in shadow mode nothing the AI produces reaches records,
approvals or the outbox. `effects(ws)` counts the rows each job could otherwise write; a test
takes it before and after the job and asserts the only difference is `shadow_runs`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select, text

from app.ai.router.recording import FeatureGate
from app.core.ai_features import AIFeature, FeatureDecision
from app.core.constants import ActorType
from app.core.shadow import ShadowJob
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.shadow import AIJobMetricDaily, ShadowMatch, ShadowRun
from app.services.ai_feature_service import AIFeatureGate
from app.services.shadow.compare import CompareReport, ShadowCompareService
from tests.integration.conftest import Workspace

FEATURES = "/api/v1/ai/features"
ACCURACY = "/api/v1/ai/accuracy"

# Everything a job could write on its way to a suggestion, a proposal or a send.
EFFECT_TABLES = (
    "approvals",
    "outbox",
    "document_fields",
    "field_evidence",
    "message_analyses",
    "commitments",
    "requirements",
    "follow_ups",
    "follow_up_steps",
    "tasks",
    "payments_received",
    "payment_allocations",
    "freight_quote_lines",
    "milestones",
)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def set_mode(client: httpx.AsyncClient, ws: Workspace, key: str, mode: str) -> dict[str, Any]:
    r = await client.put(f"{FEATURES}/{key}", json={"mode": mode}, headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def effects(ws: Workspace) -> dict[str, int]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        out: dict[str, int] = {}
        for table in EFFECT_TABLES:
            out[table] = int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())
        return out


async def runs(ws: Workspace, job: ShadowJob | None = None) -> list[ShadowRun]:
    stmt = select(ShadowRun).order_by(ShadowRun.created_at)
    if job is not None:
        stmt = stmt.where(ShadowRun.job == job.value)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list((await s.execute(stmt)).scalars())


async def matches(ws: Workspace, job: ShadowJob | None = None) -> list[ShadowMatch]:
    stmt = select(ShadowMatch)
    if job is not None:
        stmt = stmt.where(ShadowMatch.job == job.value)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list((await s.execute(stmt)).scalars())


async def metrics(ws: Workspace) -> list[AIJobMetricDaily]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list((await s.execute(select(AIJobMetricDaily))).scalars())


async def compare_and_rollup(ws: Workspace, now: datetime) -> CompareReport:
    service = ShadowCompareService(ws.sessions)
    report = await service.compare_tenant(sys_ctx(ws), now=now)
    assert report.errors == [], report.errors
    await service.rollup_tenant(sys_ctx(ws), now=now)
    return report


async def accuracy_of(
    client: httpx.AsyncClient, ws: Workspace, job: ShadowJob, **params: str
) -> dict[str, Any]:
    r = await client.get(ACCURACY, params={"job": job.value, **params}, headers=ws.headers())
    assert r.status_code == 200, r.text
    [row] = r.json()["jobs"]
    assert isinstance(row, dict)
    return row


class DbFeatureGate:
    """The router's switch backstop over the workspace's real switches (as in production), for
    routers built in tests: shadow calls succeed only inside a shadow scope."""

    def __init__(self, ws: Workspace) -> None:
        self._gate = AIFeatureGate.on(ws.sessions)

    async def feature_decision(self, ctx: TenantContext, feature: AIFeature) -> FeatureDecision:
        return await self._gate.decision(ctx, feature)


def gate_for(ws: Workspace) -> FeatureGate:
    return DbFeatureGate(ws)
