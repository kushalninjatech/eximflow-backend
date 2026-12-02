"""Legal entities (ADR 0130): the default entity, CRUD with If-Match, idempotency and archive,
the mirror with the workspace profile, numbering per entity, records following their parent's
entity, inter-company trades and the group summary without double counting."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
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
    transition,
    with_etag,
)
from tests.integration.orders_support import PO, line


async def test_every_workspace_has_a_default_entity_from_its_profile(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rows = (await ok(await client.get(ENTITIES, headers=ws.headers())))["items"]
    assert len(rows) == 1
    entity = rows[0]
    assert entity["is_default"] is True
    assert entity["code"] == "IN"
    assert (entity["country"], entity["base_currency"], entity["pack"]) == ("IN", "INR", "IN")
    detail = await ok(await client.get(f"{ENTITIES}/{entity['id']}", headers=ws.headers()))
    assert detail["location_count"] == 0
    assert detail["registrations"] == []


async def test_create_entity_creates_its_party_and_is_idempotent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    key = {"Idempotency-Key": f"ent-{uuid.uuid4()}"}
    body = {
        "code": "dxb",
        "legal_name": "Synthetic Trading FZE",
        "country": "ae",
        "base_currency": "aed",
        "timezone": "Asia/Dubai",
    }
    first = await client.post(ENTITIES, json=body, headers={**ws.headers(), **key})
    created = await ok(first, 201)
    assert created["code"] == "DXB"
    assert created["is_default"] is False
    assert first.headers["ETag"] == 'W/"1"'
    replay = await ok(await client.post(ENTITIES, json=body, headers={**ws.headers(), **key}), 201)
    assert replay["id"] == created["id"]
    party = await ok(await client.get(f"{API}/parties/{created['party_id']}", headers=ws.headers()))
    assert sorted(party["roles"]) == ["customer", "supplier"]
    assert party["country"] == "AE"
    problem(await client.post(ENTITIES, json=body, headers=ws.headers()), 409, "entity_code_taken")
    bad_zone = {**body, "code": "X1", "timezone": "Mars/Base"}
    problem(await client.post(ENTITIES, json=bad_zone, headers=ws.headers()), 422)


async def test_entity_party_must_be_live_and_unshared(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    taken = {"code": "SG", "legal_name": "Synthetic Pte", "country": "SG", "base_currency": "SGD"}
    problem(
        await client.post(
            ENTITIES, json={**taken, "party_id": dxb["party_id"]}, headers=ws.headers()
        ),
        409,
        "entity_party_taken",
    )
    problem(
        await client.post(
            ENTITIES, json={**taken, "party_id": str(uuid.uuid4())}, headers=ws.headers()
        ),
        422,
        "party_not_found",
    )


async def test_workspace_profile_and_default_entity_mirror_each_other(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.patch(
        f"{API}/workspace", json={"legal_name": "Synthetic Exports Pvt Ltd"}, headers=ws.headers()
    )
    await ok(r)
    entity = await default_entity(client, ws)
    assert entity["legal_name"] == "Synthetic Exports Pvt Ltd"
    patched = await client.patch(
        f"{ENTITIES}/{entity['id']}",
        json={"trade_name": "SynthEx"},
        headers=with_etag(ws.headers(), entity["version"]),
    )
    await ok(patched)
    workspace = await ok(await client.get(f"{API}/workspace", headers=ws.headers()))
    assert workspace["trade_name"] == "SynthEx"


async def test_patch_needs_if_match_and_a_current_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    url = f"{ENTITIES}/{dxb['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(url, json={"notes": "x"}, headers=with_etag(ws.headers(), 9))
    assert stale.status_code == 412
    problem(
        await client.patch(
            url, json={"is_default": False}, headers=with_etag(ws.headers(), dxb["version"])
        ),
        422,
    )


async def test_making_another_entity_default_moves_the_workspace_profile(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = await default_entity(client, ws)
    dxb = await dubai_entity(client, ws)
    r = await client.patch(
        f"{ENTITIES}/{dxb['id']}",
        json={"is_default": True},
        headers=with_etag(ws.headers(), dxb["version"]),
    )
    assert (await ok(r))["is_default"] is True
    rows = (await ok(await client.get(ENTITIES, headers=ws.headers())))["items"]
    assert [e["code"] for e in rows if e["is_default"]] == ["DXB"]
    assert next(e for e in rows if e["id"] == old["id"])["is_default"] is False
    workspace = await ok(await client.get(f"{API}/workspace", headers=ws.headers()))
    assert (workspace["country"], workspace["base_currency"]) == ("AE", "AED")


async def test_archive_refuses_the_default_and_entities_with_open_work(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    default = await default_entity(client, ws)
    problem(
        await client.delete(
            f"{ENTITIES}/{default['id']}", headers=with_etag(ws.headers(), default["version"])
        ),
        409,
        "entity_default",
    )
    dxb = await dubai_entity(client, ws)
    so = await sales_order(
        client, ws, await customer(client, ws), await acetone(client, ws), entity_id=dxb["id"]
    )
    body = problem(
        await client.delete(
            f"{ENTITIES}/{dxb['id']}", headers=with_etag(ws.headers(), dxb["version"])
        ),
        409,
        "has_dependents",
    )
    assert body["details"]["dependents"][0]["refs"] == [so["ref"]]
    spare = await dubai_entity(client, ws, code="SPARE")
    r = await client.delete(
        f"{ENTITIES}/{spare['id']}", headers=with_etag(ws.headers(), spare["version"])
    )
    assert r.status_code == 204
    archived = await ok(await client.get(f"{ENTITIES}/{spare['id']}", headers=ws.headers()))
    assert archived["archived_at"] is not None
    problem(
        await client.patch(
            f"{ENTITIES}/{spare['id']}", json={"notes": "x"}, headers=with_etag(ws.headers(), 2)
        ),
        409,
        "subject_archived",
    )
    # A record can't be created in an archived entity.
    problem(
        await client.post(
            f"{API}/orders/requirements",
            json={"entity_id": spare["id"], "lines": []},
            headers=ws.headers(),
        ),
        422,
        "entity_not_found",
    )


async def test_only_settings_managers_write_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sales, _ = await member_headers(client, ws, Role.SALES)
    viewer, _ = await member_headers(client, ws, Role.VIEWER)
    body = {"code": "UK", "legal_name": "Synthetic Ltd", "country": "GB", "base_currency": "GBP"}
    assert (await client.post(ENTITIES, json=body, headers=sales)).status_code == 403
    assert (await client.get(ENTITIES, headers=viewer)).status_code == 200
    assert (await client.get(f"{ENTITIES}/group-summary", headers=sales)).status_code == 403


async def test_other_workspaces_never_see_an_entity(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    assert (
        await client.get(f"{ENTITIES}/{dxb['id']}", headers=other_ws.headers())
    ).status_code == 404
    rows = (await ok(await client.get(ENTITIES, headers=other_ws.headers())))["items"]
    assert [e["code"] for e in rows] == ["DE"]
    body = {
        "customer_id": await customer(client, other_ws),
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Hamburg",
        "lines": [line(await acetone(client, other_ws))],
        "entity_id": dxb["id"],
    }
    problem(await client.post(SO, json=body, headers=other_ws.headers()), 422, "entity_not_found")


async def test_records_follow_their_parent_and_the_chosen_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    default = await default_entity(client, ws)
    buyer, acet = await customer(client, ws), await acetone(client, ws)
    # Named entity.
    so = await sales_order(client, ws, buyer, acet, entity_id=dxb["id"], payment_method="advance")
    assert so["entity_id"] == dxb["id"]
    # The chosen entity (X-Entity-Id) for a record without a parent.
    chosen = {**ws.headers(), "X-Entity-Id": dxb["id"]}
    req = await ok(
        await client.post(f"{API}/orders/requirements", json={"lines": []}, headers=chosen), 201
    )
    assert req["entity_id"] == dxb["id"]
    plain = await ok(
        await client.post(f"{API}/orders/requirements", json={"lines": []}, headers=ws.headers()),
        201,
    )
    assert plain["entity_id"] == default["id"]
    # A shipment from the Dubai order is Dubai's even while the caller works in another entity.
    await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))
    shipped = await client.post(
        f"{SO}/{so['id']}/shipments",
        json={"destination_country": "DE"},
        headers={**ws.headers(), "X-Entity-Id": default["id"]},
    )
    shipment = await ok(shipped, 201)
    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as s:
        entity_of = (
            await s.execute(
                text("SELECT entity_id FROM shipments WHERE id = :id"),
                {"id": shipment["id"]},
            )
        ).scalar_one()
    assert str(entity_of) == dxb["id"]
    bad = await client.get(ENTITIES, headers={**ws.headers(), "X-Entity-Id": "nope"})
    assert bad.status_code == 400
    unknown = await client.get(ENTITIES, headers={**ws.headers(), "X-Entity-Id": str(uuid.uuid4())})
    problem(unknown, 403, "entity_forbidden")


async def test_numbering_per_entity(client: httpx.AsyncClient, ws: Workspace) -> None:
    dxb = await dubai_entity(client, ws)
    url = f"{ENTITIES}/{dxb['id']}/numbering-series"
    assert await ok(await client.get(url, headers=ws.headers())) == []
    workspace_series = await ok(await client.get(f"{API}/numbering-series", headers=ws.headers()))
    so_template = next(s for s in workspace_series if s["key"] == "sales_order")["template"]
    problem(
        await client.put(
            f"{url}/sales_order", json={"template": so_template}, headers=ws.headers()
        ),
        409,
        "numbering_template_taken",
    )
    put = await client.put(
        f"{url}/sales_order", json={"template": "DXB-SO-{seq:4}"}, headers=ws.headers()
    )
    series = await ok(put)
    assert series["template"] == "DXB-SO-{seq:4}"
    unknown = await client.put(
        f"{url}/no_such_key", json={"template": "X-{seq:3}"}, headers=ws.headers()
    )
    assert unknown.status_code == 404
    buyer, acet = await customer(client, ws), await acetone(client, ws)
    dubai_so = await sales_order(client, ws, buyer, acet, entity_id=dxb["id"])
    assert dubai_so["ref"] == "DXB-SO-0001"
    india_so = await sales_order(client, ws, buyer, acet)
    assert india_so["ref"].startswith("SO/")
    # Changing an existing series needs its version.
    stale = await client.put(
        f"{url}/sales_order",
        json={"template": "DXB-S-{seq:4}"},
        headers=with_etag(ws.headers(), 7),
    )
    assert stale.status_code == 412


async def test_intercompany_sale_creates_the_linked_purchase(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    default = await default_entity(client, ws)
    india_party = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": "Synthetic Exports Pvt Ltd",
                "roles": ["supplier"],
                "country": "IN",
            },
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{ENTITIES}/{default['id']}",
            json={"party_id": india_party["id"]},
            headers=with_etag(ws.headers(), default["version"]),
        )
    )
    dxb = await dubai_entity(client, ws)
    acet = await acetone(client, ws)
    so = await sales_order(client, ws, dxb["party_id"], acet, qty="500", price="2.0000")
    url = f"{SO}/{so['id']}/intercompany-purchase-order"
    problem(await client.post(url, json={}, headers=ws.headers()), 409, "intercompany_status")
    await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))
    key = {"Idempotency-Key": f"ic-{uuid.uuid4()}"}
    po = await ok(await client.post(url, json={}, headers={**ws.headers(), **key}), 201)
    assert po["entity_id"] == dxb["id"]
    assert po["supplier_id"] == india_party["id"]
    assert po["trade_direction"] == "import"
    assert po["currency"] == "USD"
    assert po["total_amount"] == so["total_amount"]
    replay = await ok(await client.post(url, json={}, headers={**ws.headers(), **key}), 201)
    assert replay["id"] == po["id"]
    problem(await client.post(url, json={}, headers=ws.headers()), 409, "intercompany_exists")
    links = (await ok(await client.get(f"{ENTITIES}/intercompany-links", headers=ws.headers())))[
        "items"
    ]
    assert [(lk["sales_order_ref"], lk["purchase_order_ref"]) for lk in links] == [
        (so["ref"], po["ref"])
    ]
    assert (links[0]["seller_entity_code"], links[0]["buyer_entity_code"]) == ("IN", "DXB")
    got = await ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    assert got["lines"][0]["quantity"] == "500.0000"
    external = await sales_order(client, ws, await customer(client, ws), acet)
    await ok(await transition(client, ws, f"{SO}/{external['id']}", "confirmed"))
    problem(
        await client.post(
            f"{SO}/{external['id']}/intercompany-purchase-order", json={}, headers=ws.headers()
        ),
        409,
        "intercompany_not",
    )


async def test_group_summary_counts_intercompany_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    default = await default_entity(client, ws)
    india_party = await ok(
        await client.post(
            f"{API}/parties",
            json={"legal_name": "Synthetic India Ltd", "roles": ["supplier"], "country": "IN"},
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{ENTITIES}/{default['id']}",
            json={"party_id": india_party["id"]},
            headers=with_etag(ws.headers(), default["version"]),
        )
    )
    acet = await acetone(client, ws)
    external = await sales_order(
        client, ws, await customer(client, ws), acet, qty="1000", price="1.0000"
    )
    internal = await sales_order(client, ws, dxb["party_id"], acet, qty="500", price="1.0000")
    for so in (external, internal):
        await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))
    await ok(
        await client.post(
            f"{SO}/{internal['id']}/intercompany-purchase-order", json={}, headers=ws.headers()
        ),
        201,
    )
    summary = await ok(await client.get(f"{ENTITIES}/group-summary", headers=ws.headers()))
    assert summary["base_currency"] == "INR"
    by_code = {e["code"]: e for e in summary["entities"]}
    india_sales = by_code["IN"]["open_sales_orders"]
    assert india_sales == [{"currency": "USD", "external": "1000.0000", "intercompany": "500.0000"}]
    dubai_buys = by_code["DXB"]["open_purchase_orders"]
    assert dubai_buys == [{"currency": "USD", "external": "0.0000", "intercompany": "500.0000"}]
    consolidated = {c["measure"]: c for c in summary["consolidated"]}
    # No USD/INR rate yet: the external USD amount is reported, not guessed.
    assert consolidated["open_sales_orders"]["amount"] == "0.0000"
    assert consolidated["open_sales_orders"]["unconverted"][0]["external"] == "1000.0000"
    today = summary["as_of"]
    await ok(
        await client.post(
            f"{API}/fx-rates",
            json={"base": "USD", "quote": "INR", "rate": "83.5000", "rate_date": today},
            headers=ws.headers(),
        ),
        201,
    )
    summary = await ok(await client.get(f"{ENTITIES}/group-summary", headers=ws.headers()))
    consolidated = {c["measure"]: c for c in summary["consolidated"]}
    # 1,000 USD external only: the 500 USD inter-company sale and purchase are left out.
    assert consolidated["open_sales_orders"]["amount"] == "83500.0000"
    assert consolidated["open_purchase_orders"]["amount"] == "0.0000"


async def test_an_intercompany_sale_within_one_country_is_a_local_purchase(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    default = await default_entity(client, ws)
    seller_party = await ok(
        await client.post(
            f"{API}/parties",
            json={"legal_name": "Synthetic Mills Pvt Ltd", "roles": ["supplier"], "country": "IN"},
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{ENTITIES}/{default['id']}",
            json={"party_id": seller_party["id"]},
            headers=with_etag(ws.headers(), default["version"]),
        )
    )
    sister = await ok(
        await client.post(
            ENTITIES,
            json={
                "code": "IN2",
                "legal_name": "Synthetic Trading Pvt Ltd",
                "country": "IN",
                "base_currency": "INR",
            },
            headers=ws.headers(),
        ),
        201,
    )
    so = await sales_order(client, ws, sister["party_id"], await acetone(client, ws))
    await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))
    po = await ok(
        await client.post(
            f"{SO}/{so['id']}/intercompany-purchase-order", json={}, headers=ws.headers()
        ),
        201,
    )
    assert po["entity_id"] == sister["id"]
    assert po["trade_direction"] == "export"
