"""Members limited to some legal entities (ADR 0130 §3): every read and write of entity-scoped
records is filtered by the ORM for them, whichever module serves it."""

from __future__ import annotations

import uuid

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    ENTITIES,
    SO,
    acetone,
    customer,
    default_entity,
    dubai_entity,
    member_headers,
    ok,
    problem,
    sales_order,
)
from tests.integration.orders_support import line


async def _restrict(
    client: httpx.AsyncClient, ws: Workspace, member_id: str, entity_ids: list[str] | None
) -> dict[str, object]:
    url = f"{API}/workspace/members/{member_id}/entities"
    return await ok(await client.put(url, json={"entity_ids": entity_ids}, headers=ws.headers()))


async def test_a_restricted_member_sees_and_writes_only_their_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    india = await default_entity(client, ws)
    buyer, acet = await customer(client, ws), await acetone(client, ws)
    india_so = await sales_order(client, ws, buyer, acet)
    dubai_so = await sales_order(client, ws, buyer, acet, entity_id=dxb["id"])
    sales, member_id = await member_headers(client, ws, Role.SALES)
    limited = await _restrict(client, ws, member_id, [dxb["id"]])
    assert limited == {
        "member_id": member_id,
        "entity_ids": [dxb["id"]],
        "restricted": True,
        "home_entity_id": dxb["id"],
    }
    listed = (await ok(await client.get(SO, headers=sales)))["items"]
    assert [s["id"] for s in listed] == [dubai_so["id"]]
    assert (await client.get(f"{SO}/{india_so['id']}", headers=sales)).status_code == 404
    assert (await client.get(f"{SO}/{dubai_so['id']}", headers=sales)).status_code == 200
    # Search and lookup go through the same filter.
    hits = (
        await ok(await client.get(f"{API}/search", params={"q": india_so["ref"]}, headers=sales))
    )["items"]
    assert india_so["id"] not in {h["subject_id"] for h in hits}
    lookup = await client.get(f"{API}/lookup", params={"ref": india_so["ref"]}, headers=sales)
    assert lookup.status_code == 404 or lookup.json()["matches"] == []
    # New records land in the home entity; another entity is refused.
    mine = await sales_order(client, ws, buyer, acet, headers=sales)
    assert mine["entity_id"] == dxb["id"]
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(acet)],
        "entity_id": india["id"],
    }
    problem(await client.post(SO, json=body, headers=sales), 403, "entity_forbidden")
    problem(
        await client.get(SO, headers={**sales, "X-Entity-Id": india["id"]}), 403, "entity_forbidden"
    )
    entities = (await ok(await client.get(ENTITIES, headers=sales)))["items"]
    assert [e["code"] for e in entities] == ["DXB"]
    assert (await client.get(f"{ENTITIES}/{india['id']}", headers=sales)).status_code == 404
    # Lifting the limit restores every entity.
    await _restrict(client, ws, member_id, None)
    listed = (await ok(await client.get(SO, headers=sales)))["items"]
    assert {s["id"] for s in listed} >= {india_so["id"], dubai_so["id"]}


async def test_limiting_members_is_for_member_managers_and_never_owners(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    sales, member_id = await member_headers(client, ws, Role.SALES)
    url = f"{API}/workspace/members/{member_id}/entities"
    assert (
        await client.put(url, json={"entity_ids": [dxb["id"]]}, headers=sales)
    ).status_code == 403
    problem(
        await client.put(url, json={"entity_ids": [str(uuid.uuid4())]}, headers=ws.headers()),
        422,
        "entity_not_found",
    )
    members = await ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    owner = next(m for m in members if m["role"] == "owner")  # type: ignore[attr-defined]
    problem(
        await client.put(
            f"{API}/workspace/members/{owner['membership_id']}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        ),
        422,
        "owner_unrestricted",
    )
    unknown = await client.get(
        f"{API}/workspace/members/{uuid.uuid4()}/entities", headers=ws.headers()
    )
    assert unknown.status_code == 404
    read = await ok(await client.get(url, headers=ws.headers()))
    assert read["restricted"] is False
    assert read["entity_ids"] == []


async def test_a_restricted_admin_cannot_manage_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    admin, member_id = await member_headers(client, ws, Role.ADMIN)
    await _restrict(client, ws, member_id, [dxb["id"]])
    body = {"code": "UK", "legal_name": "Synthetic Ltd", "country": "GB", "base_currency": "GBP"}
    problem(await client.post(ENTITIES, json=body, headers=admin), 403, "entity_restricted")
    problem(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": None},
            headers=admin,
        ),
        403,
        "entity_restricted",
    )


async def test_archiving_a_members_only_entity_never_widens_their_access(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    buyer, acet = await customer(client, ws), await acetone(client, ws)
    india_so = await sales_order(client, ws, buyer, acet)
    spare = await dubai_entity(client, ws, code="SPARE")
    sales, member_id = await member_headers(client, ws, Role.SALES)
    await _restrict(client, ws, member_id, [spare["id"]])
    archived = await client.delete(
        f"{ENTITIES}/{spare['id']}", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert archived.status_code == 204
    listed = (await ok(await client.get(SO, headers=sales)))["items"]
    assert india_so["id"] not in {s["id"] for s in listed}
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(acet)],
    }
    problem(await client.post(SO, json=body, headers=sales), 403, "entity_forbidden")
