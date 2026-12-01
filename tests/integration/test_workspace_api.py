"""Workspace settings, members and numbering series through the API."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import AuditRepository
from app.repositories.numbering import NumberingRepository
from app.services.numbering_service import NumberingService
from tests.integration.conftest import Workspace


async def test_get_and_update_workspace(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    assert (await client.get("/api/v1/workspace", headers=h)).json()["base_currency"] == "INR"
    r = await client.patch(
        "/api/v1/workspace",
        json={"timezone": "Asia/Kolkata", "trade_roles": ["exporter", "importer"]},
        headers=h,
    )
    assert r.status_code == 200
    assert r.json()["trade_roles"] == ["exporter", "importer"]
    audit = (await client.get("/api/v1/audit", params={"subject_type": "tenant"}, headers=h)).json()
    assert audit["items"][0]["changes"]["timezone"] == {"from": "UTC", "to": "Asia/Kolkata"}


@pytest.mark.parametrize(
    "body",
    [
        {"fiscal_year_start_month": 13},
        {"base_currency": "rupee"},
        {"trade_roles": []},
        {"slug": "x"},
    ],
)
async def test_workspace_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, object]
) -> None:
    assert (
        await client.patch("/api/v1/workspace", json=body, headers=ws.headers())
    ).status_code == 422


async def test_only_settings_managers_change_the_workspace(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    assert (await client.get("/api/v1/workspace", headers=ops)).status_code == 200
    assert (
        await client.patch("/api/v1/workspace", json={"name": "X"}, headers=ops)
    ).status_code == 403


async def _members(client: httpx.AsyncClient, ws: Workspace) -> dict[str, dict[str, object]]:
    rows = (await client.get("/api/v1/workspace/members", headers=ws.headers())).json()
    return {str(m["role"]): m for m in rows}


async def test_members_list_and_role_change(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ws.add_member(Role.VIEWER, name="Vik Viewer")
    members = await _members(client, ws)
    assert set(members) == {"owner", "viewer"}
    viewer = members["viewer"]
    r = await client.patch(
        f"/api/v1/workspace/members/{viewer['membership_id']}",
        json={"role": "finance", "approval_limit_amount": "5000", "approval_limit_currency": "USD"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "finance"
    assert r.json()["approval_limit_amount"] == "5000.0000"


async def test_cannot_remove_the_last_owner(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = (await _members(client, ws))["owner"]
    r = await client.patch(
        f"/api/v1/workspace/members/{owner['membership_id']}",
        json={"role": "admin"},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "A workspace needs at least one owner."


async def test_admin_cannot_promote_to_owner_or_touch_owner(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    await ws.add_member(Role.VIEWER)
    members = await _members(client, ws)
    r = await client.patch(
        f"/api/v1/workspace/members/{members['viewer']['membership_id']}",
        json={"role": "owner"},
        headers=admin,
    )
    assert r.status_code == 403
    r = await client.patch(
        f"/api/v1/workspace/members/{members['owner']['membership_id']}",
        json={"role": "viewer"},
        headers=admin,
    )
    assert r.status_code == 403


async def test_ops_cannot_manage_members(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    owner = (await _members(client, ws))["owner"]
    r = await client.patch(
        f"/api/v1/workspace/members/{owner['membership_id']}", json={"role": "viewer"}, headers=ops
    )
    assert r.status_code == 403


async def test_approval_limit_needs_currency(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = (await _members(client, ws))["owner"]
    r = await client.patch(
        f"/api/v1/workspace/members/{owner['membership_id']}",
        json={"approval_limit_amount": "100"},
        headers=ws.headers(),
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- numbering


async def test_default_series_are_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    rows = (await client.get("/api/v1/numbering-series", headers=ws.headers())).json()
    keys = {r["key"]: r for r in rows}
    assert keys["proforma"]["template"] == "PI/{fy}/{seq:3}"
    assert keys["shipment"]["next_value"] == 1


async def test_preview_and_custom_template(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    with clock.frozen_at(datetime(2026, 12, 1, tzinfo=UTC)):
        r = await client.get("/api/v1/numbering-series/proforma/preview", headers=h)
        assert r.json() == {"key": "proforma", "next_number": "PI/26-27/001"}
        r = await client.put(
            "/api/v1/numbering-series/shipment",
            json={"template": "MER-EXP-{seq:5}", "next_value": 418},
            headers=h,
        )
        assert r.status_code == 200
        r = await client.get("/api/v1/numbering-series/shipment/preview", headers=h)
        assert r.json()["next_number"] == "MER-EXP-00418"


@pytest.mark.parametrize(
    "template", ["NO-SEQUENCE", "X-{seq}", "X-{seq:4}-{seq:2}", "X-{month}-{seq:3}", "X-{seq:4}}"]
)
async def test_invalid_templates_are_422(
    client: httpx.AsyncClient, ws: Workspace, template: str
) -> None:
    r = await client.put(
        "/api/v1/numbering-series/rfq", json={"template": template}, headers=ws.headers()
    )
    assert r.status_code == 422


async def test_unknown_series_preview_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (
        await client.get("/api/v1/numbering-series/spaceship/preview", headers=ws.headers())
    ).status_code == 404


async def _next(ws: Workspace, key: str, fy_start: int = 4) -> str:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        svc = NumberingService(
            ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=fy_start
        )
        return await svc.next(key)


async def test_next_resets_at_the_fiscal_year_boundary(ws: Workspace) -> None:
    with clock.frozen_at(datetime(2027, 3, 31, 12, tzinfo=UTC)):
        assert await _next(ws, "proforma") == "PI/26-27/001"
        assert await _next(ws, "proforma") == "PI/26-27/002"
    with clock.frozen_at(datetime(2027, 4, 1, 0, 5, tzinfo=UTC)):
        assert await _next(ws, "proforma") == "PI/27-28/001"


async def test_concurrent_next_never_duplicates(ws: Workspace) -> None:
    numbers = await asyncio.gather(*(_next(ws, "shipment") for _ in range(15)))
    assert len(set(numbers)) == 15
    assert sorted(numbers) == [f"EXP-{i:04d}" for i in range(1, 16)]


async def test_series_are_isolated_per_tenant(ws: Workspace, other_ws: Workspace) -> None:
    a = await _next(ws, "rfq")
    b = await _next(other_ws, "rfq", fy_start=1)
    assert a == b == "RFQ-0001"
