"""Profile, signature, workspace switcher, roles and approval limits (ADR 0077)."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from app.core.permissions import Permission, permissions_for
from app.services.provisioning_service import ProvisioningService
from tests.access_support import png
from tests.integration.access.conftest import API, add_member, if_match
from tests.integration.conftest import Workspace

LIMITS = f"{API}/settings/approval-limits"


async def test_update_my_profile(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.patch(
        f"{API}/me",
        json={"full_name": "Asha Rao", "phone": "+919812345678", "timezone": "Asia/Kolkata",
              "language": "hi"},
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["full_name"], body["timezone"], body["language"]) == (
        "Asha Rao",
        "Asia/Kolkata",
        "hi",
    )
    me = (await client.get(f"{API}/me", headers=ws.headers())).json()
    assert me["phone"] == "+919812345678"
    assert me["has_signature"] is False
    for bad in ({"timezone": "Mars/Base"}, {"phone": "98123"}, {"role": "owner"}):
        assert (await client.patch(f"{API}/me", json=bad, headers=ws.headers())).status_code == 422


async def test_any_member_updates_only_their_own_profile(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await add_member(client, ws, Role.VIEWER)
    r = await client.patch(f"{API}/me", json={"full_name": "Vik"}, headers=viewer.headers)
    assert r.status_code == 200
    assert r.json()["user_id"] == viewer.user_id
    owner = (await client.get(f"{API}/me", headers=ws.headers())).json()
    assert owner["full_name"] != "Vik"


async def test_signature_upload(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(
        f"{API}/me/signature", files={"file": ("sig.png", png(300, 90), "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert (r.json()["width"], r.json()["height"]) == (300, 90)
    assert r.json()["url"]
    assert (await client.get(f"{API}/me", headers=ws.headers())).json()["has_signature"] is True
    bad = await client.put(
        f"{API}/me/signature", files={"file": ("sig.png", b"GIF89a....", "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert bad.status_code == 415
    big = await client.put(
        f"{API}/me/signature", files={"file": ("sig.png", png(4000, 2000), "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert big.status_code in (413, 422)


async def test_workspace_switcher_lists_active_memberships(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    me = (await client.get(f"{API}/me", headers=ws.headers())).json()
    await ProvisioningService(other_ws.sessions).add_member(
        other_ws.tenant_id,
        email=me["email"],
        full_name="Synthetic Owner",
        role=Role.FINANCE,
        auth_provider="fake",
        auth_subject=ws.owner_subject,
    )
    rows = (await client.get(f"{API}/me/workspaces", headers=ws.headers())).json()
    by_id = {r["tenant_id"]: r for r in rows}
    assert set(by_id) == {str(ws.tenant_id), str(other_ws.tenant_id)}
    assert by_id[str(ws.tenant_id)]["is_current"] is True
    assert by_id[str(other_ws.tenant_id)]["role"] == "finance"
    assert by_id[str(other_ws.tenant_id)]["external_org_id"] == other_ws.org
    # The other workspace's owner sees only theirs.
    theirs = (await client.get(f"{API}/me/workspaces", headers=other_ws.headers())).json()
    assert [r["tenant_id"] for r in theirs] == [str(other_ws.tenant_id)]


async def test_roles_list_every_role_with_permissions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add_member(client, ws, Role.SALES)
    rows = (await client.get(f"{API}/roles", headers=ws.headers())).json()
    assert [r["role"] for r in rows] == [r.value for r in Role]
    by_role = {r["role"]: r for r in rows}
    for role in Role:
        keys = {p["key"] for p in by_role[role.value]["permissions"]}
        assert keys == {p.value for p in permissions_for(role)}
    assert by_role["finance"]["sees_full_bank_details"] is True
    assert by_role["admin"]["sees_full_bank_details"] is False
    assert by_role["owner"]["member_count"] == 1
    assert by_role["sales"]["member_count"] == 1
    viewer = await add_member(client, ws, Role.VIEWER)
    assert (await client.get(f"{API}/roles", headers=viewer.headers)).status_code == 200


async def test_approval_limits_round_trip_with_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(LIMITS, headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"0"'
    assert r.json()["role_limits"] == []
    body = {
        "role_limits": [
            {"role": "finance", "amount": "50000", "currency": "USD"},
            {"role": "operations", "amount": "5000", "currency": "USD"},
        ],
        "margin_floor_pct": "8",
        "payment_threshold": {"amount": "100000", "currency": "USD"},
    }
    assert (await client.put(LIMITS, json=body, headers=ws.headers())).status_code == 428
    put = await client.put(LIMITS, json=body, headers=if_match(ws.headers(), 0))
    assert put.status_code == 200, put.text
    assert put.headers["etag"] == 'W/"1"'
    assert put.json()["margin_floor_pct"] == "8.0000"
    assert put.json()["payment_threshold"] == {"amount": "100000.0000", "currency": "USD"}
    stale = await client.put(LIMITS, json=body, headers=if_match(ws.headers(), 0))
    assert stale.status_code == 412
    cleared = await client.put(LIMITS, json={}, headers=if_match(ws.headers(), 1))
    assert cleared.json()["payment_threshold"] is None
    assert cleared.json()["version"] == 2


async def test_approval_limit_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    expected = {
        Role.ADMIN: (200, 403),
        Role.FINANCE: (200, 403),
        Role.SALES: (403, 403),
        Role.OPERATIONS: (403, 403),
        Role.PURCHASING: (403, 403),
        Role.VIEWER: (403, 403),
    }
    for role, (read, write) in expected.items():
        m = await add_member(client, ws, role)
        assert (await client.get(LIMITS, headers=m.headers)).status_code == read, role
        r = await client.put(LIMITS, json={}, headers=if_match(m.headers, 0))
        assert r.status_code == write, role
    assert Permission.FINANCE_WRITE in permissions_for(Role.OWNER)
