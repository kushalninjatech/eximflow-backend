"""`run_report` (#600): the pure outcome builders, the catalogue entry and the permission and
entity-scope rules, without a database."""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.purser.tools import (
    TOOLS_BY_NAME,
    RecordRef,
    RunReportInput,
    ToolDefinition,
    permitted_tools,
)
from app.ai.reports.planner import UNKNOWN_FILTER, Dropped
from app.clients.llm.schema import strict_json_schema
from app.core import copy
from app.core.constants import ActorType, Role
from app.core.permissions import Permission, permissions_for
from app.core.purser_constants import ToolKind, ToolStatus
from app.core.report_constants import ColumnType, ReportKey
from app.core.reports import CATALOGUE
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.schemas.report import (
    ReportAmountRead,
    ReportColumnRead,
    ReportData,
    ReportGroupBlock,
    ReportRow,
    ReportTotalsRead,
)
from app.services.purser.toolbox import (
    RUN_REPORT_ROWS,
    PurserToolbox,
    ToolContext,
    refused_outcome,
    report_outcome,
)


def _data(next_cursor: str | None = None) -> tuple[ReportData, uuid.UUID, uuid.UUID]:
    s1, s2 = uuid.uuid4(), uuid.uuid4()
    columns = [
        ReportColumnRead(
            key="ref",
            label="Shipment",
            type=ColumnType.REF,
            link_type="shipment",
            sortable=True,
            summable=False,
        ),
        ReportColumnRead(
            key="value",
            label="Value",
            type=ColumnType.MONEY,
            currency="INR",
            sortable=True,
            summable=True,
        ),
    ]
    rows = [
        ReportRow(
            id=uuid.uuid4(),
            group="g1",
            values={"ref": "EXP-1", "value": Decimal("12500.50")},
            links={"ref": s1},
        ),
        ReportRow(
            id=uuid.uuid4(),
            group="g1",
            values={"ref": "EXP-1", "value": Decimal("1.00")},
            links={"ref": s1},
        ),
        ReportRow(
            id=uuid.uuid4(),
            group="g2",
            values={"ref": "EXP-2", "value": Decimal("3.25")},
            links={"ref": s2},
        ),
    ]
    amount = [ReportAmountRead(currency="INR", amount=Decimal("12504.75"))]
    data = ReportData(
        key=ReportKey.SHIPMENT_REGISTER,
        title="Shipment register",
        as_of=date(2026, 12, 8),
        time_zone="Asia/Kolkata",
        generated_at=datetime(2026, 12, 8, tzinfo=UTC),
        base_currency="INR",
        filters={"q": "EXP"},
        group_by=None,
        sort="-ref",
        columns=columns,
        costs_visible=True,
        amounts_visible=True,
        rows=rows,
        groups=[ReportGroupBlock(key="g1", label="G1", count=2, values={"value": amount})],
        totals=ReportTotalsRead(count=3, values={"value": amount}),
        rates=[],
        missing_rates=[],
        notes=[],
        next_cursor=next_cursor,
    )
    return data, s1, s2


def test_ac1_report_outcome_shape() -> None:
    data, s1, s2 = _data()
    out = report_outcome(data)
    assert out.status is ToolStatus.OK
    assert set(out.data) == {
        "report", "title", "as_of", "base_currency", "filters", "group_by", "sort", "columns",
        "rows", "groups", "totals", "costs_visible", "amounts_visible", "missing_rates", "notes",
        "more",
    }  # fmt: skip
    assert out.data["report"] == "shipment-register"
    assert out.data["more"] is False
    assert out.data["columns"][0] == {  # type: ignore[index]
        "key": "ref", "label": "Shipment", "type": "ref", "currency": None,
    }  # fmt: skip
    rows: Any = out.data["rows"]
    assert len(rows) == 3
    assert all(set(r) == {"group", "values"} for r in rows)
    assert rows[0]["values"]["value"] == "12500.50"
    assert isinstance(rows[0]["values"]["value"], str)
    assert json.dumps(out.data)  # serialisable, no Decimal left
    assert out.records == (RecordRef("shipment", s1, "EXP-1"), RecordRef("shipment", s2, "EXP-2"))
    assert report_outcome(_data("abc")[0]).data["more"] is True


def test_ac2_refused_outcome_carries_the_reports_filters() -> None:
    report = CATALOGUE[ReportKey.SHIPMENT_REGISTER]
    out = refused_outcome(report, [Dropped("buyer_country", UNKNOWN_FILTER)])
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["report_refused"]
    assert out.records == ()
    assert out.data["dropped"] == [{"key": "buyer_country", "reason": "unknown_filter"}]
    entry: Any = out.data["report"]
    assert entry["key"] == "shipment-register"
    assert {"filters", "group_by", "sort"} <= set(entry)
    assert all(f["key"] for f in entry["filters"])


def _user(perms: frozenset[Permission], entities: frozenset[uuid.UUID] | None) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), membership_id=uuid.uuid4(),
        role=Role.VIEWER, email="x@example.test", permissions=perms, entity_ids=entities,
    )  # fmt: skip


class _StopError(Exception):
    pass


def _toolbox(user: CurrentUser, seen: list[TenantContext]) -> PurserToolbox:
    @asynccontextmanager
    async def scope(ctx: TenantContext) -> Any:
        seen.append(ctx)
        raise _StopError
        yield  # pragma: no cover

    tc = ToolContext(
        ctx=TenantContext(tenant_id=user.tenant_id, actor_type=ActorType.HUMAN), actor=user,
        conversation_id=uuid.uuid4(), question="q",
    )  # fmt: skip
    return PurserToolbox(tc, scope)


async def test_ac5_without_trade_read_the_tool_is_denied() -> None:
    perms = frozenset(permissions_for(Role.VIEWER) - {Permission.TRADE_READ})
    assert "run_report" not in {t.name for t in permitted_tools(perms)}
    seen: list[TenantContext] = []
    tool = TOOLS_BY_NAME["run_report"]
    out = await _toolbox(_user(perms, None), seen).execute(
        tool, RunReportInput(report_key=ReportKey.ORDER_BOOK)
    )
    assert out.status is ToolStatus.DENIED
    assert out.message == copy.PURSER["tool_denied"]
    assert seen == []


@pytest.mark.parametrize("restricted", [True, False])
async def test_ac5_session_carries_the_members_entity_scope(restricted: bool) -> None:
    entities = frozenset({uuid.uuid4()}) if restricted else None
    seen: list[TenantContext] = []
    box = _toolbox(_user(frozenset(permissions_for(Role.VIEWER)), entities), seen)
    with pytest.raises(_StopError):
        await box.execute(
            TOOLS_BY_NAME["run_report"], RunReportInput(report_key=ReportKey.ORDER_BOOK)
        )
    [ctx] = seen
    assert ctx.entity_scope == entities
    assert ctx.tenant_id == box.tc.ctx.tenant_id


def test_ac6_run_report_is_a_trusted_read_tool() -> None:
    tool: ToolDefinition = TOOLS_BY_NAME["run_report"]
    assert tool.kind is ToolKind.READ
    assert tool.permission is Permission.TRADE_READ
    assert "agent" not in tool.description.lower()
    assert copy.PURSER_TOOL_LABELS["run_report"]
    schema = strict_json_schema(RunReportInput)
    assert schema["additionalProperties"] is False
    blob = json.dumps(schema)
    for key in ReportKey:
        assert key.value in blob
    assert RUN_REPORT_ROWS == 25


def test_ac6_input_bounds() -> None:
    ok = RunReportInput.model_validate({"report_key": "order-book", "filters": []})
    assert ok.group_by is None
    bad: list[dict[str, Any]] = [
        {"report_key": "order-book", "sql": "x"},
        {"report_key": "nope"},
        {"report_key": "order-book", "filters": [{"key": "q", "value": "a"}] * 31},
        {"report_key": "order-book", "group_by": "g" * 61},
        {"report_key": "order-book", "sort": "s" * 61},
    ]
    for payload in bad:
        with pytest.raises(ValidationError):
            RunReportInput.model_validate(payload)
