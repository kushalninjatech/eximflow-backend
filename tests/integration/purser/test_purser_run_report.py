"""Purser's `run_report` tool against the database (#600, ADR 0456): the report catalogue as the
caller sees it, all-or-nothing validation, role visibility and tenant isolation."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.ai.purser.tools import TOOLS_BY_NAME, RecordRef, ToolOutcome
from app.core import copy
from app.core.purser_constants import ToolStatus
from app.core.report_constants import ReportKey, Sensitivity
from app.core.reports import CATALOGUE
from app.db.session import tenant_session
from app.models.report_question_run import ReportQuestionRun
from app.schemas.report import ReportData
from app.services.purser.toolbox import PurserToolbox, ToolContext
from app.services.purser_service import human_ctx
from app.services.report_service import ReportService
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    SALES_NO_COSTS,
    create_role,
    member_with_role,
)
from tests.integration.purser.conftest import current_user, seed_demo, system_ctx

pytestmark = pytest.mark.asyncio

SHIPMENTS = "shipment-register"


async def box(ws: Workspace, headers: dict[str, str] | None = None) -> PurserToolbox:
    user = await current_user(ws, headers)
    return PurserToolbox.on_sessions(
        ToolContext(ctx=human_ctx(user), actor=user, conversation_id=uuid.uuid4(), question="q?"),
        ws.sessions,
    )


async def run(b: PurserToolbox, args: dict[str, Any]) -> ToolOutcome:
    tool = TOOLS_BY_NAME["run_report"]
    return await b.execute(tool, tool.input_model.model_validate(args))


@pytest.fixture
def data_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    original = ReportService.data

    async def spy(self: ReportService, key: str, **kwargs: Any) -> ReportData:
        calls.append({"key": key, **kwargs})
        return await original(self, key, **kwargs)

    monkeypatch.setattr(ReportService, "data", spy)
    return calls


async def test_ac1_run_report_returns_rows_and_citable_records(
    client: httpx.AsyncClient, ws: Workspace, data_calls: list[dict[str, Any]]
) -> None:
    demo = await seed_demo(client, ws)
    out = await run(
        await box(ws),
        {"report_key": SHIPMENTS, "filters": [{"key": "q", "value": "EXP-0377"}]},
    )
    assert out.status is ToolStatus.OK, out.message
    assert out.data["report"] == SHIPMENTS
    assert out.data["filters"] == {"q": "EXP-0377"}
    rows: Any = out.data["rows"]
    assert len(rows) == 1
    assert all(set(r) == {"group", "values"} for r in rows)
    assert RecordRef("shipment", demo.delayed, "EXP-0377") in out.records
    assert len(data_calls) == 1
    assert data_calls[0]["cursor"] is None
    assert data_calls[0]["limit"] == 25
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        assert await s.scalar(select(func.count()).select_from(ReportQuestionRun)) == 0


async def test_ac2_refused_items_run_nothing(
    client: httpx.AsyncClient, ws: Workspace, data_calls: list[dict[str, Any]]
) -> None:
    await seed_demo(client, ws)
    out = await run(
        await box(ws),
        {
            "report_key": SHIPMENTS,
            "filters": [
                {"key": "buyer_country", "value": "DE"},
                {"key": "risk_level", "value": 2.0},
            ],
            "group_by": "nope",
        },
    )
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["report_refused"]
    assert out.data["dropped"] == [
        {"key": "buyer_country", "reason": "unknown_filter"},
        {"key": "risk_level", "reason": "not_a_number_filter"},
        {"key": "group_by", "reason": "unknown_group"},
    ]
    entry: Any = out.data["report"]
    assert entry["key"] == SHIPMENTS
    assert out.records == ()
    assert data_calls == []


async def test_ac3_report_not_in_the_pack_is_not_available(
    other_ws: Workspace, data_calls: list[dict[str, Any]]
) -> None:
    out = await run(await box(other_ws), {"report_key": "realisation-pending"})
    assert out.status is ToolStatus.NOT_AVAILABLE
    assert out.message == copy.PURSER["report_not_offered"]
    offered: Any = out.data["reports"]
    assert offered == sorted(offered)
    assert "realisation-pending" not in offered
    assert "receivables-ageing" in offered
    assert data_calls == []


async def test_ac4_cost_hidden_role_sees_no_cost_columns(
    client: httpx.AsyncClient, ws: Workspace, data_calls: list[dict[str, Any]]
) -> None:
    await seed_demo(client, ws)
    role = await create_role(client, ws, SALES_NO_COSTS)
    hidden = await member_with_role(client, ws, role)
    cost_columns = {
        c.key for c in CATALOGUE[ReportKey.ORDER_BOOK].columns if c.sensitivity is Sensitivity.COSTS
    }
    assert "margin_pct" in cost_columns
    owner = await run(await box(ws), {"report_key": "order-book"})
    assert owner.status is ToolStatus.OK, owner.message
    owner_cols: Any = owner.data["columns"]
    assert "margin_pct" in {c["key"] for c in owner_cols}
    assert owner.data["costs_visible"] is True

    out = await run(await box(ws, hidden), {"report_key": "order-book"})
    assert out.status is ToolStatus.OK, out.message
    cols: Any = out.data["columns"]
    assert not cost_columns & {c["key"] for c in cols}
    assert out.data["costs_visible"] is False

    data_calls.clear()
    refused = await run(await box(ws, hidden), {"report_key": "order-book", "group_by": "supplier"})
    assert refused.status is ToolStatus.ERROR
    assert refused.data["dropped"] == [{"key": "group_by", "reason": "unknown_group"}]
    assert data_calls == []
    control = await run(await box(ws), {"report_key": "order-book", "group_by": "supplier"})
    assert control.status is ToolStatus.OK, control.message


async def test_ac5_tenant_b_sees_none_of_tenant_as_rows(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    demo = await seed_demo(client, ws)
    mine = await run(await box(ws), {"report_key": SHIPMENTS})
    assert mine.status is ToolStatus.OK, mine.message
    assert RecordRef("shipment", demo.delayed, "EXP-0377") in mine.records
    out = await run(await box(other_ws), {"report_key": SHIPMENTS})
    assert out.status is ToolStatus.OK, out.message
    assert out.data["rows"] == []
    assert out.records == ()
