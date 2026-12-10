"""Operator workspace list and detail (#715, ADR 0704): held and pending workspaces listed, deleted
ones on request, members with role and last active, credits and usage, no business records."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
from sqlalchemy import update

from app.core.ai_usage import Meter
from app.core.constants import Role, TenantStatus
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole, PlatformHold
from app.db.session import tenant_session
from app.models.tenant import Tenant
from tests.integration.ai_credits.support import grant
from tests.integration.ai_usage.support import sys_ctx
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.messages.support import buyer, thread
from tests.integration.ops.conftest import PersonFactory
from tests.integration.platform_holds.ops_workspaces_support import (
    OPS,
    add_usage,
    add_usage_credits,
    code_of,
    detail_url,
    hold,
    human_audit,
    one,
    row_of,
)

D = Decimal


async def test_list_includes_held_and_filters(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
    make_workspace: WorkspaceFactory,
) -> None:
    operator = await make_person(OperatorRole.REVIEWER)
    headers = operator.headers(staff_org)
    await hold(ws, PlatformHold.SUSPENDED)
    await hold(other_ws, PlatformHold.PENDING_APPROVAL)
    await grant(ws, 1500)
    rows = await one(await client.get(OPS, headers=headers, params={"limit": 500}))
    mine = row_of(rows, ws)
    assert mine is not None
    assert row_of(rows, other_ws) is not None
    assert mine["hold"] == "suspended"
    assert mine["hold_since"] is not None
    assert mine["members"] == 1
    assert (mine["credit_state"], D(mine["credits_balance"])) == ("ok", D(1500))
    assert "hold_reason" not in mine
    assert not any(r["tenant_id"] == str(PLATFORM_TENANT_ID) for r in rows)
    created = [r["created_at"] for r in rows]
    assert created == sorted(created, reverse=True)

    async def listed(**params: object) -> list[dict[str, object]]:
        found = await one(await client.get(OPS, headers=headers, params={**params, "limit": 500}))
        return [r for r in found if r["tenant_id"] in {str(ws.tenant_id), str(other_ws.tenant_id)}]

    assert [r["tenant_id"] for r in await listed(hold="suspended")] == [str(ws.tenant_id)]
    assert [r["tenant_id"] for r in await listed(hold="pending_approval")] == [
        str(other_ws.tenant_id)
    ]
    assert await listed(hold="declined") == []
    assert await listed(hold="none") == []
    free = await make_workspace()
    unheld = [str(free.tenant_id)]
    none_ids = {
        r["tenant_id"]
        for r in await one(
            await client.get(OPS, headers=headers, params={"hold": "none", "limit": 500})
        )
    }
    assert set(unheld) <= none_ids
    assert not none_ids & {str(ws.tenant_id), str(other_ws.tenant_id)}
    assert len(await listed(hold="any")) == 2
    by_slug = await one(await client.get(OPS, headers=headers, params={"q": mine["slug"].upper()}))
    assert [r["tenant_id"] for r in by_slug] == [str(ws.tenant_id)]
    # A `%` is matched literally.
    assert await one(await client.get(OPS, headers=headers, params={"q": "%"})) == []
    bad = await client.get(OPS, headers=headers, params={"hold": "nope"})
    assert bad.status_code == 422
    assert (await client.get(OPS, headers=headers, params={"limit": 501})).status_code == 422


async def test_deleted_only_on_request(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Tenant)
            .where(Tenant.id == ws.tenant_id)
            .values(status=TenantStatus.DELETED.value)
        )
    params = {"limit": 500}
    assert row_of(await one(await client.get(OPS, headers=headers, params=params)), ws) is None
    rows = await one(
        await client.get(OPS, headers=headers, params={**params, "include_deleted": True})
    )
    gone = row_of(rows, ws)
    assert gone is not None
    assert (gone["status"], gone["members"], gone["credit_state"]) == ("deleted", 0, "not_metered")
    detail = await one(await client.get(detail_url(ws), headers=headers))
    assert detail["members_list"] == []
    assert detail["status"] == "deleted"


async def test_detail_members_credits_usage(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    await ws.add_member(Role.VIEWER, name="Vera Viewer")
    await grant(ws, 1500)
    await human_audit(ws)
    period = await add_usage(ws, Meter.DOCUMENT_PAGES_READ, 12, "0.60000000")
    await add_usage_credits(ws, Meter.DOCUMENT_PAGES_READ, "4.5", "1495.5")
    await add_usage_credits(ws, Meter.DOCUMENT_PAGES_READ, "3", "1492.5")
    await hold(ws, PlatformHold.SUSPENDED, "Bulk sign-ups")
    d = await one(await client.get(detail_url(ws), headers=headers))
    assert (d["hold"], d["hold_reason"], d["members"]) == ("suspended", "Bulk sign-ups", 2)
    assert d["status"] == "active"
    assert d["timezone"] == "UTC"
    by_name = {m["full_name"]: m for m in d["members_list"]}
    owner = next(m for m in d["members_list"] if m["role"] == "owner")
    assert owner["last_active_at"] is not None
    assert by_name["Vera Viewer"]["role"] == "viewer"
    assert by_name["Vera Viewer"]["last_active_at"] is None
    assert "@" in by_name["Vera Viewer"]["email"]
    assert (D(d["credits_balance"]), D(d["credits_cycle_credited"])) == (D(1500), D(1500))
    assert D(d["credits_used_cycle"]) == D("7.5")
    assert d["credits_cycle_started_at"] is not None
    assert d["usage_period"] == period
    [line] = d["usage"]
    assert (line["meter"], D(line["quantity"])) == ("document_pages_read", D(12))
    assert D(line["credits"]) == D("7.5")
    assert D(d["cost_usd_mtd"]) == D("0.6")


async def test_last_active_ignores_old_and_non_human_rows(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    await ws.add_member(Role.VIEWER, name="Old Olga")
    await ws.add_member(Role.VIEWER, name="Bot Bruno")
    await ws.add_member(Role.VIEWER, name="Recent Rita")
    first = await one(await client.get(detail_url(ws), headers=headers))
    ids = {m["full_name"]: uuid.UUID(m["user_id"]) for m in first["members_list"]}
    await human_audit(ws, ids["Old Olga"], age=timedelta(days=100))
    await human_audit(ws, ids["Bot Bruno"], actor_type="system")
    await human_audit(ws, ids["Recent Rita"], age=timedelta(days=10))
    d = await one(await client.get(detail_url(ws), headers=headers))
    seen = {m["full_name"]: m["last_active_at"] for m in d["members_list"]}
    assert seen["Old Olga"] is None
    assert seen["Bot Bruno"] is None
    assert seen["Recent Rita"] is not None


async def test_detail_has_no_business_records(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    b = await buyer(client, ws)
    await thread(ws, party_id=b.party, text="Confidential cargo price list Q4")
    r = await client.get(detail_url(ws), headers=headers)
    assert r.status_code == 200, r.text
    listed = await client.get(OPS, headers=headers, params={"limit": 500})
    for text in (r.text, listed.text):
        assert "Rhein Synthetic" not in text
        assert "Confidential cargo" not in text
        assert "rhein-synthetic.example" not in text


async def test_platform_and_unknown_404(
    client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    for tenant_id in (PLATFORM_TENANT_ID, uuid.uuid4()):
        url = f"{OPS}/{tenant_id}"
        code_of(await client.get(url, headers=headers), 404, "workspace_not_found")
        code_of(
            await client.post(f"{url}/suspend", headers=headers, json={"reason": "x"}),
            404,
            "workspace_not_found",
        )
        code_of(
            await client.post(f"{url}/resume", headers=headers, json={}),
            404,
            "workspace_not_found",
        )


async def test_members_only_of_that_workspace(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    headers = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    await other_ws.add_member(Role.ADMIN, name="Other Admin")
    d = await one(await client.get(detail_url(ws), headers=headers))
    assert d["members"] == 1
    assert len(d["members_list"]) == 1
    assert "Other Admin" not in str(d)
    other = await one(await client.get(detail_url(other_ws), headers=headers))
    assert len(other["members_list"]) == 2


async def test_member_token_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    for method, url in (
        ("GET", OPS),
        ("GET", detail_url(ws)),
        ("POST", f"{detail_url(ws)}/suspend"),
        ("POST", f"{detail_url(ws)}/resume"),
    ):
        r = await client.request(method, url, headers=ws.headers(), json={"reason": "x"})
        code_of(r, 403, "operator_only")


async def test_reviewer_cannot_suspend(
    client: httpx.AsyncClient,
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    headers = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    assert (await client.get(detail_url(ws), headers=headers)).status_code == 200
    r = await client.post(f"{detail_url(ws)}/suspend", headers=headers, json={"reason": "x"})
    code_of(r, 403, "operator_only")
    r = await client.post(f"{detail_url(ws)}/resume", headers=headers, json={})
    code_of(r, 403, "operator_only")
    d = await one(await client.get(detail_url(ws), headers=headers))
    assert d["hold"] is None
