"""Purser's `list_alerts` tool reads the alerts feed (#669, ADR 0058, ADR 0700): the same items in
the same order as `GET /alerts` for that member, nothing the member may not see, typed input.
Needs Docker (it runs the toolbox on the real feed); the fixtures are the integration ones."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import tests.integration.conftest as stack
from app.ai.purser.tools import TOOLS_BY_NAME, ToolOutcome
from app.core import clock
from app.core.constants import Role
from app.core.purser_constants import ToolStatus
from app.services.approval_service import ApprovalSettings
from app.services.purser.toolbox import PurserToolbox, ToolContext
from app.services.purser_service import human_ctx
from tests.integration.alerts.test_alert_kinds_sales_docs import (
    MISSING_TWO,
    NOW,
    _approved_sent,
    _shipment,
)
from tests.integration.conftest import Workspace
from tests.integration.orders_support import master
from tests.integration.payments.support import customer, invoice, ok, sales_order
from tests.integration.purser.conftest import current_user
from tests.integration.sales.support import set_limits

# The integration stack's fixtures (Postgres, migrations, workspaces), reused as they are.
stack_settings = stack.stack_settings
app_engine = stack.app_engine
owner_engine = stack.owner_engine
owner_sessions = stack.owner_sessions
first_load = stack.first_load
reference_data = stack.reference_data
app_sessions = stack.app_sessions
api_engine = stack.api_engine
api_sessions = stack.api_sessions
app = stack.app
make_workspace = stack.make_workspace
ws = stack.ws

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not stack._docker_available(), reason="Docker daemon unreachable"),
]

PROCEEDS = {"proceeds_deadline_passed", "proceeds_deadline_near"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def box(ws: Workspace, headers: dict[str, str]) -> PurserToolbox:
    user = await current_user(ws, headers)
    return PurserToolbox.on_sessions(
        ToolContext(ctx=human_ctx(user), actor=user, conversation_id=uuid.uuid4(), question="q?"),
        ws.sessions,
        approval_settings=ApprovalSettings(),
    )


async def run(b: PurserToolbox, args: dict[str, Any]) -> ToolOutcome:
    tool = TOOLS_BY_NAME["list_alerts"]
    return await b.execute(tool, tool.input_model.model_validate(args))


async def test_ac5_list_alerts_matches_the_feed(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_limits(client, ws, floor="10")
    m = await master(client, ws)
    await _shipment(client, ws, cutoff_in=2, docs=MISSING_TWO)
    await _approved_sent(client, ws, m, days_ago=1)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    await invoice(client, ws, so["id"], amount="100.00", issue_date="2025-01-15")

    owner = ws.headers()
    feed = ok(await client.get("/api/v1/alerts", params={"limit": 5}, headers=owner))
    assert {i["kind"] for i in feed["items"]} >= {
        "documents_incomplete",
        "quotation_below_margin_floor",
        "proceeds_deadline_passed",
    }
    out = await run(await box(ws, owner), {"mine": False, "limit": 5})
    assert out.status is ToolStatus.OK
    assert out.data is not None
    assert [i["key"] for i in out.data["items"]] == [i["key"] for i in feed["items"]]  # type: ignore[index, union-attr]
    assert out.data["counts"]["total"] == feed["counts"]["total"]  # type: ignore[index]
    first = out.data["items"][0]  # type: ignore[index]
    assert set(first) == {  # type: ignore[arg-type]
        "key",
        "kind",
        "severity",
        "title",
        "message",
        "due_on",
        "days_left",
        "amount",
        "assignee_name",
        "href",
    }
    by_type = {(r.type, str(r.id)) for r in out.records}
    for item in feed["items"]:
        if item["kind"] in ("documents_incomplete", "quotation_below_margin_floor"):
            assert (item["subject"]["type"], item["subject"]["id"]) in by_type

    # Operations has no finance access: no finance kinds, and it matches its own feed.
    ops = await ws.add_member(Role.OPS)
    ops_feed = ok(await client.get("/api/v1/alerts", params={"limit": 5}, headers=ops))
    ops_out = await run(await box(ws, ops), {"mine": False, "limit": 5})
    assert ops_out.status is ToolStatus.OK
    assert ops_out.data is not None
    kinds = {i["kind"] for i in ops_out.data["items"]}  # type: ignore[index, union-attr]
    assert kinds
    assert not kinds & PROCEEDS
    assert [i["key"] for i in ops_out.data["items"]] == [  # type: ignore[index, union-attr]
        i["key"] for i in ops_feed["items"]
    ]

    # Typed input: unknown fields are refused, and a kind filter works.
    with pytest.raises(ValidationError):
        TOOLS_BY_NAME["list_alerts"].input_model.model_validate({"limit": 5, "bogus": True})
    only = await run(await box(ws, owner), {"kinds": ["documents_incomplete"]})
    assert only.data is not None
    assert {i["kind"] for i in only.data["items"]} == {"documents_incomplete"}  # type: ignore[index, union-attr]
