"""API keys carry their member's legal-entity limits (#617, ADR 0146 §2, ADR 0130 §3): a key of a
member limited to entity A lists, reads and writes only A's records, live as the member's list
changes; `X-Entity-Id` is honoured with the session's rules after the key's own checks; a manager
limited to some entities can't make a key for a member who works in more. Two entities of one
Indian workspace, synthetic data built through the API in each."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from tests.integration.conftest import Workspace
from tests.integration.orders_support import REQ, requirement
from tests.integration.payments.support import (
    NOW,
    customer,
    invoice,
    sales_order,
    shipment,
)
from tests.integration.platform_access.support import (
    API,
    KEYS,
    MEMBERS,
    bearer,
    create_key,
    member_id,
    ok,
    problem,
)

ENTITIES = f"{API}/entities"
SHIPMENTS = f"{API}/shipments"
SALES_ORDERS = f"{API}/orders/sales-orders"
INVOICES = f"{API}/invoices"
SCOPES = ["shipments:read", "orders:read", "orders:write", "invoices:read"]
# (resource, its list/read path)
ROUTES = (
    ("shipments", SHIPMENTS),
    ("requirements", REQ),
    ("sales_orders", SALES_ORDERS),
    ("invoices", INVOICES),
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _lut(ws: Workspace, entity_id: str, number: str) -> None:
    """A live LUT for an Indian entity (its invoices are issued under it, #60)."""
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        s.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                entity_id=uuid.UUID(entity_id),
                country="IN",
                type_code="LUT",
                number=number,
                valid_to=date(2099, 3, 31),
                print_on_documents=False,
            )
        )


async def _limit(
    client: httpx.AsyncClient, ws: Workspace, membership: str, entity_ids: list[str]
) -> None:
    await ok(
        await client.put(
            f"{MEMBERS}/{membership}/entities",
            json={"entity_ids": entity_ids},
            headers=ws.headers(),
        )
    )


async def _restricted(
    client: httpx.AsyncClient, ws: Workspace, entity_ids: list[str]
) -> tuple[dict[str, str], str]:
    """A new admin limited to `entity_ids` (none: unrestricted); their headers and membership."""
    headers = await ws.add_member(Role.ADMIN)
    membership = await member_id(client, ws, headers)
    if entity_ids:
        await _limit(client, ws, membership, entity_ids)
    return headers, membership


@dataclass(frozen=True)
class Setup:
    a: str
    b: str
    ids_a: dict[str, frozenset[str]]
    ids_b: dict[str, frozenset[str]]
    member_a: dict[str, str]
    member_a_id: str
    key_a: dict[str, Any]
    owner_key: dict[str, Any]


async def _records(client: httpx.AsyncClient, ws: InEntity) -> dict[str, frozenset[str]]:
    cust = await customer(client, ws)
    req = await requirement(client, ws, cust)
    so = await sales_order(client, ws, cust)
    s = await shipment(client, ws, cust, None)
    inv = await invoice(client, ws, so["id"], lut=False, amount="1000.00")
    return {
        "shipments": frozenset({s["id"]}),
        "requirements": frozenset({req["id"]}),
        "sales_orders": frozenset({so["id"]}),
        "invoices": frozenset({inv["id"]}),
    }


async def _entity(client: httpx.AsyncClient, ws: Workspace) -> str:
    return str(
        (
            await ok(
                await client.post(
                    ENTITIES,
                    json={
                        "code": f"G{uuid.uuid4().hex[:3].upper()}",
                        "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                        "country": "IN",
                        "base_currency": "INR",
                        "timezone": "Asia/Kolkata",
                    },
                    headers=ws.headers(),
                ),
                201,
            )
        )["id"]
    )


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> Setup:
    entities = (await ok(await client.get(ENTITIES, headers=ws.headers())))["items"]
    a = str(next(e for e in entities if e["is_default"])["id"])
    b = await _entity(client, ws)
    await _lut(ws, a, "AD2703260000004")
    await _lut(ws, b, "AD2703260000005")
    ids_a = await _records(client, _in(ws, a))
    ids_b = await _records(client, _in(ws, b))
    member_a, member_a_id = await _restricted(client, ws, [a])
    key_a = await create_key(client, ws, SCOPES, member_id=member_a_id)
    owner_key = await create_key(client, ws, SCOPES)
    return Setup(a, b, ids_a, ids_b, member_a, member_a_id, key_a, owner_key)


async def _listed(client: httpx.AsyncClient, path: str, token: str) -> frozenset[str]:
    page = await ok(await client.get(path, params={"limit": 100}, headers=bearer(token)))
    return frozenset(str(i["id"]) for i in page["items"])


async def _requirement_count(ws: Workspace) -> int:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text("SELECT count(*) FROM requirements"))).scalar_one())


async def _requirement_entity(ws: Workspace, req_id: str) -> str:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        row = await s.execute(
            text("SELECT entity_id FROM requirements WHERE id = :id"), {"id": req_id}
        )
        return str(row.scalar_one())


def _req_body(cust: str) -> dict[str, Any]:
    return {
        "customer_id": cust,
        "source_channel": "email",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "destination_country": "DE",
        "lines": [{"description": "Acetone 99.5% min", "quantity": "16000", "unit": "KGM"}],
    }


# ---------------------------------------------------------------- AC1


@pytest.mark.parametrize(("resource", "path"), ROUTES)
async def test_a_limited_members_key_lists_only_their_entitys_records(
    client: httpx.AsyncClient, ws: Workspace, resource: str, path: str
) -> None:
    st = await _setup(client, ws)
    listed = await _listed(client, path, st.key_a["token"])
    assert st.ids_b[resource].isdisjoint(listed)
    assert st.ids_a[resource] <= listed


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize(("resource", "path"), ROUTES)
async def test_a_limited_members_key_cannot_read_another_entitys_record(
    client: httpx.AsyncClient, ws: Workspace, resource: str, path: str
) -> None:
    st = await _setup(client, ws)
    token = st.key_a["token"]
    (theirs,) = st.ids_b[resource]
    r = await client.get(f"{path}/{theirs}", headers=bearer(token))
    body = problem(r, 404)
    # A plain problem (the path is echoed in `instance`), no field of B's record.
    assert set(body) <= {"type", "title", "status", "detail", "instance", "traceId", "details"}
    assert st.b not in r.text
    (mine,) = st.ids_a[resource]
    assert (await ok(await client.get(f"{path}/{mine}", headers=bearer(token))))["id"] == mine


# ---------------------------------------------------------------- AC3


async def test_an_unrestricted_members_key_still_sees_every_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    _, admin_id = await _restricted(client, ws, [])
    admin_key = await create_key(client, ws, SCOPES, member_id=admin_id)
    for key in (st.owner_key, admin_key):
        for resource, path in ROUTES:
            listed = await _listed(client, path, key["token"])
            assert st.ids_a[resource] | st.ids_b[resource] <= listed, (resource, key["name"])


# ---------------------------------------------------------------- AC4


async def test_a_limited_members_key_writes_only_into_their_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    token = st.key_a["token"]
    cust = await customer(client, ws)
    made = await ok(await client.post(REQ, json=_req_body(cust), headers=bearer(token)), 201)
    assert await _requirement_entity(ws, made["id"]) == st.a

    before = await _requirement_count(ws)
    r = await client.post(REQ, json=_req_body(cust), headers={**bearer(token), "X-Entity-Id": st.b})
    problem(r, 403, "entity_forbidden")
    r = await client.post(REQ, json={**_req_body(cust), "entity_id": st.b}, headers=bearer(token))
    problem(r, 403, "entity_forbidden")
    assert await _requirement_count(ws) == before

    log = await ok(await client.get(f"{KEYS}/{st.key_a['id']}/requests", headers=ws.headers()))
    posts = [i for i in log["items"] if i["method"] == "POST" and i["path"] == REQ]
    # The create and the body-refused call passed the key's checks; the header-refused one is
    # logged with its own outcome.
    assert sorted(i["outcome"] for i in posts) == ["allowed", "allowed", "entity_forbidden"]


async def test_an_unknown_x_entity_id_is_refused_like_a_foreign_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    token = st.key_a["token"]

    def shape(r: httpx.Response) -> dict[str, Any]:
        body = problem(r, 403, "entity_forbidden")
        return {k: v for k, v in body.items() if k not in {"traceId", "instance"}}

    foreign = await client.get(SHIPMENTS, headers={**bearer(token), "X-Entity-Id": st.b})
    unknown = await client.get(
        SHIPMENTS, headers={**bearer(token), "X-Entity-Id": str(uuid.uuid4())}
    )
    assert shape(unknown) == shape(foreign)


async def test_a_key_of_a_member_limited_to_archived_entities_sees_and_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    c = await _entity(client, ws)
    _, member = await _restricted(client, ws, [c])
    key = await create_key(client, ws, SCOPES, member_id=member)
    entity = await ok(await client.get(f"{ENTITIES}/{c}", headers=ws.headers()))
    r = await client.delete(
        f"{ENTITIES}/{c}", headers={**ws.headers(), "If-Match": f'W/"{entity["version"]}"'}
    )
    assert r.status_code == 204, r.text

    for resource, path in ROUTES:
        listed = await _listed(client, path, key["token"])
        assert listed.isdisjoint(st.ids_a[resource] | st.ids_b[resource]), resource
    before = await _requirement_count(ws)
    cust = await customer(client, ws)
    r = await client.post(REQ, json=_req_body(cust), headers=bearer(key["token"]))
    problem(r, 403, "entity_forbidden")
    assert await _requirement_count(ws) == before


# ---------------------------------------------------------------- AC5


async def test_a_key_honours_x_entity_id_within_the_members_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    _, both_id = await _restricted(client, ws, [st.a, st.b])
    key = await create_key(client, ws, SCOPES, member_id=both_id)
    cust = await customer(client, ws)
    in_b = await ok(
        await client.post(
            REQ, json=_req_body(cust), headers={**bearer(key["token"]), "X-Entity-Id": st.b}
        ),
        201,
    )
    assert await _requirement_entity(ws, in_b["id"]) == st.b
    home = await ok(await client.post(REQ, json=_req_body(cust), headers=bearer(key["token"])), 201)
    # No header: the member's home entity, the first in their list (ADR 0130 §3).
    assert await _requirement_entity(ws, home["id"]) == st.a


# ---------------------------------------------------------------- AC6


async def test_changing_a_members_entities_applies_to_their_keys_at_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    token = st.key_a["token"]
    listed = await _listed(client, SHIPMENTS, token)
    assert st.ids_a["shipments"] <= listed
    assert st.ids_b["shipments"].isdisjoint(listed)

    await _limit(client, ws, st.member_a_id, [st.b])
    listed = await _listed(client, SHIPMENTS, token)
    assert st.ids_b["shipments"] <= listed
    assert st.ids_a["shipments"].isdisjoint(listed)

    await _limit(client, ws, st.member_a_id, [])
    listed = await _listed(client, SHIPMENTS, token)
    assert st.ids_a["shipments"] | st.ids_b["shipments"] <= listed


# ---------------------------------------------------------------- AC7


async def test_a_limited_manager_cannot_make_a_key_for_a_wider_member(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    manager = st.member_a
    _, open_id = await _restricted(client, ws, [])
    _, both_id = await _restricted(client, ws, [st.a, st.b])
    _, only_a_id = await _restricted(client, ws, [st.a])

    async def keys_of(membership: str) -> int:
        rows = (await ok(await client.get(KEYS, headers=ws.headers())))["items"]
        return sum(1 for k in rows if k["member"] and k["member"]["id"] == membership)

    for wider in (open_id, both_id):
        r = await client.post(
            KEYS,
            json={"name": "ERP", "scopes": ["shipments:read"], "member_id": wider},
            headers=manager,
        )
        body = problem(r, 403, "entity_wider_than_you")
        assert body["detail"] == (
            "You can't make or change a key for a member who works in legal entities you don't."
        )
        assert await keys_of(wider) == 0
    await create_key(client, ws, ["shipments:read"], headers=manager, member_id=only_a_id)

    owners = await create_key(client, ws, ["shipments:read"], member_id=open_id)
    r = await client.patch(
        f"{KEYS}/{owners['id']}",
        json={"name": "ERP renamed"},
        headers={**manager, "If-Match": f'W/"{owners["version"]}"'},
    )
    problem(r, 403, "entity_wider_than_you")
    r = await client.post(f"{KEYS}/{owners['id']}/rotate", json={}, headers=manager)
    problem(r, 403, "entity_wider_than_you")
    revoked = await ok(await client.post(f"{KEYS}/{owners['id']}/revoke", json={}, headers=manager))
    assert revoked["state"] == "revoked"

    # An unrestricted admin may still make a key for anyone within their role.
    open_admin, _ = await _restricted(client, ws, [])
    await create_key(client, ws, ["shipments:read"], headers=open_admin, member_id=both_id)
    await create_key(client, ws, ["shipments:read"], headers=open_admin, member_id=open_id)


# ---------------------------------------------------------------- AC8


async def test_key_refusals_come_before_the_entity_check(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    st = await _setup(client, ws)
    gone = await create_key(client, ws, SCOPES, member_id=st.member_a_id)
    await ok(await client.post(f"{KEYS}/{gone['id']}/revoke", json={}, headers=ws.headers()))
    r = await client.get(SHIPMENTS, headers={**bearer(gone["token"]), "X-Entity-Id": st.b})
    problem(r, 401)

    cust = await customer(client, ws)
    r = await client.post(
        SHIPMENTS,
        json={"customer_id": cust, "destination_country": "DE", "incoterm": "FOB"},
        headers={**bearer(st.key_a["token"]), "X-Entity-Id": st.b},
    )
    problem(r, 403, "api_key_scope_missing")
