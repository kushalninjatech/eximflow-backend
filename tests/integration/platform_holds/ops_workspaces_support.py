"""Builders for the operator workspace tests (#715): operator headers, usage, audit and holds."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.ai_usage import Meter, period_of
from app.core.platform_ops_constants import PlatformHold
from app.db.session import system_session, tenant_session
from app.models.ai_usage import AIUsageMonthly
from app.models.audit import AuditLog
from app.models.platform_ops import OpsAudit
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.ai_usage.support import set_zone, sys_ctx
from tests.integration.conftest import Workspace

OPS = "/ops/v1/workspaces"


def detail_url(ws: Workspace) -> str:
    return f"{OPS}/{ws.tenant_id}"


async def one(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return r.json()


def code_of(r: httpx.Response, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    assert (r.json().get("details") or {}).get("code") == code, r.text


def row_of(rows: list[dict[str, Any]], ws: Workspace) -> dict[str, Any] | None:
    return next((r for r in rows if r["tenant_id"] == str(ws.tenant_id)), None)


async def hold(ws: Workspace, kind: PlatformHold, reason: str = "Seeded for a test") -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, kind, reason=reason, actor_label="ops:test"
    )


async def add_usage(ws: Workspace, meter: Meter, quantity: int, cost: str) -> str:
    """A monthly usage row for the current period (workspace on UTC); returns "YYYY-MM"."""
    await set_zone(ws, "UTC")
    period: date = period_of(clock.now(), "UTC")
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            AIUsageMonthly(
                tenant_id=ws.tenant_id,
                period=period,
                meter=meter.value,
                quantity=Decimal(quantity),
                events=quantity,
                cost_usd=Decimal(cost),
            )
        )
    return period.strftime("%Y-%m")


async def human_audit(ws: Workspace) -> None:
    """A human action by the owner, as any write leaves."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            AuditLog(
                tenant_id=ws.tenant_id,
                actor_type="human",
                actor_id=ws.owner_id,
                action="update",
                subject_type="party",
                summary="Synthetic edit",
            )
        )


async def ops_rows(ws: Workspace) -> list[OpsAudit]:
    async with system_session(ws.sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(
                OpsAudit.target_type == "workspace",
                OpsAudit.target_id == str(ws.tenant_id),
                OpsAudit.action.in_(["workspace.suspended", "workspace.resumed"]),
            )
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())
