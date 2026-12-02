"""Custom roles over the API (SET-07, ADR 0145): create, read, change, archive and assign; nobody
grants more than they hold, owners keep their fixed access, nobody locks themselves out, and a
member's access follows their role at their next request."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    API,
    MEMBERS,
    ROLES,
    SALES_NO_COSTS,
    assign,
    create_role,
    customer,
    member_id,
    member_with_role,
    ok,
    problem,
    shipment_body,
)


async def test_create_read_list_and_catalogue(client: httpx.AsyncClient, ws: Workspace) -> None:
    role = await create_role(client, ws)
    assert role["kind"] == "custom"
    assert role["role"] is None
    assert {p["key"] for p in role["permissions"]} == set(SALES_NO_COSTS["permissions"])
    assert {h["field_class"] for h in role["hidden_fields"]} == {"cost", "margin", "supplier"}
    assert role["member_count"] == 0
    got = await client.get(f"{ROLES}/{role['id']}", headers=ws.headers())
    assert got.status_code == 200
    assert got.headers["ETag"] == 'W/"1"'
    listed = await ok(await client.get(ROLES, headers=ws.headers()))
    kinds = [r["kind"] for r in listed]
    assert kinds[:7] == ["fixed"] * 7
    assert role["id"] in {r["id"] for r in listed if r["kind"] == "custom"}
    catalogue = await ok(await client.get(f"{API}/permissions", headers=ws.headers()))
    data = {p["key"]: p["assignable"] for p in catalogue["permissions"]}
    assert data["workspace:data"] is False
    assert data["trade:read"] is True
    assert {c["key"] for c in catalogue["field_classes"]} == {"cost", "margin", "supplier", "bank"}
    po = next(r for r in catalogue["resources"] if r["key"] == "purchase_order")
    assert set(po["field_classes"]) == {"cost", "supplier"}


async def test_validation_refuses_owner_powers_bad_rules_and_duplicate_names(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        ROLES, json={"name": "Exporter", "permissions": ["workspace:data"]}, headers=ws.headers()
    )
    problem(r, 422, "owner_only_permission")
    r = await client.post(
        ROLES,
        json={
            "name": "Odd",
            "hidden_fields": [{"field_class": "margin", "resource": "purchase_order"}],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "invalid_hidden_field")
    role = await create_role(client, ws)
    r = await client.post(ROLES, json={"name": role["label"].upper()}, headers=ws.headers())
    problem(r, 409, "role_name_taken")
    r = await client.post(ROLES, json={"name": "Finance"}, headers=ws.headers())
    problem(r, 409, "role_name_taken")
    r = await client.post(ROLES, json={"name": " "}, headers=ws.headers())
    assert r.status_code == 422


async def test_only_member_managers_write_roles_and_any_member_reads_them(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    role = await create_role(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{ROLES}/{role['id']}", headers=viewer)).status_code == 200
    r = await client.post(ROLES, json={"name": "Nope"}, headers=viewer)
    assert r.status_code == 403
    r = await client.patch(
        f"{ROLES}/{role['id']}", json={"name": "x"}, headers={**viewer, "If-Match": 'W/"1"'}
    )
    assert r.status_code == 403
    assert (await client.delete(f"{ROLES}/{role['id']}", headers=viewer)).status_code == 403


async def test_nobody_creates_or_edits_a_role_wider_than_themselves(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    # Admins don't hold bank:reveal (ADR 0077): they can't hand it out.
    r = await client.post(
        ROLES, json={"name": "Bank peeker", "permissions": ["bank:reveal"]}, headers=admin
    )
    problem(r, 403, "role_wider_than_you")
    wide = await create_role(
        client, ws, {"name": "Treasury", "permissions": ["finance:read", "bank:reveal"]}
    )
    r = await client.patch(
        f"{ROLES}/{wide['id']}",
        json={"description": "edited by admin"},
        headers={**admin, "If-Match": 'W/"1"'},
    )
    problem(r, 403, "role_wider_than_you")
    # Within their own access it works.
    narrow = await create_role(client, ws, headers=admin)
    assert narrow["kind"] == "custom"


async def test_update_needs_if_match_and_bumps_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    role = await create_role(client, ws)
    url = f"{ROLES}/{role['id']}"
    assert (await client.patch(url, json={"name": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(
        url, json={"description": "y"}, headers={**ws.headers(), "If-Match": 'W/"9"'}
    )
    assert stale.status_code == 412
    r = await client.patch(
        url,
        json={"hidden_fields": [{"field_class": "cost", "resource": "quotation"}]},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    updated = await ok(r)
    assert updated["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    assert updated["hidden_fields"] == [{"field_class": "cost", "resource": "quotation"}]
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "custom_role", "subject_id": role["id"]},
            headers=ws.headers(),
        )
    )
    assert {e["action"] for e in history["items"]} == {"create", "update"}


async def test_assigning_changes_what_the_member_can_do_at_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    role = await create_role(
        client,
        ws,
        {
            "name": "Reader",
            "permissions": ["trade:read", "master:read"],
            "hidden_fields": [{"field_class": "cost"}],
        },
    )
    headers = await ws.add_member(Role.OPERATIONS)
    member = await member_id(client, ws, headers)
    shipment = shipment_body(await customer(client, ws))
    before = await client.post(f"{API}/shipments", json=shipment, headers=headers)
    assert before.status_code == 201, before.text
    assigned = await ok(await assign(client, ws, member, role["id"]))
    assert assigned["custom_role"] == {"id": role["id"], "name": role["label"]}
    me = await ok(await client.get(f"{API}/me", headers=headers))
    assert me["custom_role"]["id"] == role["id"]
    assert set(me["permissions"]) == {"tenant:read", "trade:read", "master:read"}
    assert {"field_class": "cost", "resource": None} in me["hidden_fields"]
    after = await client.post(f"{API}/shipments", json=shipment, headers=headers)
    assert after.status_code == 403
    members = await ok(await client.get(MEMBERS, headers=ws.headers()))
    assert (
        next(m for m in members if m["membership_id"] == member)["custom_role"]["name"]
        == (role["label"])
    )
    # Clearing it puts the fixed role back.
    cleared = await ok(await assign(client, ws, member, None))
    assert cleared["custom_role"] is None
    me = await ok(await client.get(f"{API}/me", headers=headers))
    assert "trade:write" in me["permissions"]
    assert me["custom_role"] is None


async def test_owners_keep_their_fixed_access(client: httpx.AsyncClient, ws: Workspace) -> None:
    role = await create_role(client, ws)
    owner_member = await member_id(client, ws, ws.headers())
    r = await assign(client, ws, owner_member, role["id"])
    problem(r, 409, "owner_fixed_role")
    # Making a custom-role member an owner clears the custom role.
    headers = await member_with_role(client, ws, role)
    member = await member_id(client, ws, headers)
    promoted = await ok(
        await client.patch(f"{MEMBERS}/{member}", json={"role": "owner"}, headers=ws.headers())
    )
    assert promoted["role"] == "owner"
    assert promoted["custom_role"] is None


async def test_nobody_locks_themselves_out(client: httpx.AsyncClient, ws: Workspace) -> None:
    manager_role = await create_role(
        client,
        ws,
        {"name": "People lead", "permissions": ["members:manage", "trade:read"]},
    )
    lead = await member_with_role(client, ws, manager_role, base=Role.ADMIN)
    lead_member = await member_id(client, ws, lead)
    # Editing your own role to drop members:manage is refused.
    r = await client.patch(
        f"{ROLES}/{manager_role['id']}",
        json={"permissions": ["trade:read"]},
        headers={**lead, "If-Match": 'W/"1"'},
    )
    problem(r, 409, "self_lockout")
    # So is giving yourself a role without it.
    reader = await create_role(client, ws, {"name": "Plain", "permissions": ["trade:read"]})
    problem(await assign(client, ws, lead_member, reader["id"], headers=lead), 409, "self_lockout")


async def test_assignment_follows_the_assigners_own_access(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    treasury = await create_role(
        client, ws, {"name": "Treasury", "permissions": ["finance:read", "bank:reveal"]}
    )
    admin = await ws.add_member(Role.ADMIN)
    target = await member_id(client, ws, await ws.add_member(Role.VIEWER))
    problem(await assign(client, ws, target, treasury["id"], headers=admin), 403)
    unknown = "01936b2e-0000-7000-8000-000000000000"
    problem(await assign(client, ws, target, unknown), 422, "role_not_found")


async def test_archive_refuses_roles_in_use_then_archives(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    role = await create_role(client, ws)
    headers = await member_with_role(client, ws, role)
    r = await client.delete(f"{ROLES}/{role['id']}", headers=ws.headers())
    body = problem(r, 409, "has_dependents")
    assert body["details"]["dependents"]["members"] == 1
    await assign(client, ws, await member_id(client, ws, headers), None)
    archived = await ok(await client.delete(f"{ROLES}/{role['id']}", headers=ws.headers()))
    assert archived["archived_at"] is not None
    listed = await ok(await client.get(ROLES, headers=ws.headers()))
    assert role["id"] not in {r["id"] for r in listed}
    with_archived = await ok(
        await client.get(ROLES, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert role["id"] in {r["id"] for r in with_archived}
    other = await member_id(client, ws, await ws.add_member(Role.SALES))
    problem(await assign(client, ws, other, role["id"]), 409, "role_archived")
    # The name is free again.
    again = await create_role(client, ws, name=role["label"])
    assert again["id"] != role["id"]


async def test_roles_are_invisible_across_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    role = await create_role(client, ws)
    assert (await client.get(f"{ROLES}/{role['id']}", headers=other_ws.headers())).status_code == (
        404
    )
    listed = await ok(await client.get(ROLES, headers=other_ws.headers()))
    assert role["id"] not in {r["id"] for r in listed}
    foreigner = await member_id(client, other_ws, await other_ws.add_member(Role.SALES))
    problem(await assign(client, other_ws, foreigner, role["id"]), 422, "role_not_found")
    r = await client.patch(
        f"{ROLES}/{role['id']}",
        json={"name": "hijack"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404
