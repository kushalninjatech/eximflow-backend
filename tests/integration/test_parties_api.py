"""Parties, addresses and contacts through the API: CRUD, search, pagination, concurrency,
idempotency, permissions, tenant isolation, audit and events."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace

URL = "/api/v1/parties"


def party(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "legal_name": "Rhein Chemie Synthetic GmbH",
        "roles": ["customer"],
        "country": "DE",
        "email_domains": ["rhein-chemie.example"],
        "default_currency": "EUR",
        "payment_terms_days": 45,
    }
    body.update(overrides)
    return body


async def create(client: httpx.AsyncClient, ws: Workspace, **overrides: Any) -> dict[str, Any]:
    r = await client.post(URL, json=party(**overrides), headers=ws.headers())
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- create / read


async def test_create_returns_201_with_etag(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        URL, json=party(tax_ids=[{"type": "VAT", "value": "DE 987 654 328"}]), headers=ws.headers()
    )
    assert r.status_code == 201
    body = r.json()
    assert r.headers["etag"] == 'W/"1"'
    assert body["version"] == 1
    assert body["roles"] == ["customer"]
    # Validated and normalised by the DE pack (ADR 0078).
    assert body["tax_ids"] == [
        {
            "type": "VAT",
            "value": "DE987654328",
            "status": "verified",
            "check": "check_digit",
            "name": "VAT identification number",
            "issue": None,
        }
    ]
    assert body["is_active"] is True
    uuid.UUID(body["id"])


async def test_create_normalises_input(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = await create(
        client,
        ws,
        legal_name="  Busan Textile Co., Ltd.  ",
        country="kr",
        default_currency="usd",
        roles=["customer", "consignee", "customer"],
        email_domains=["@Busan-Textile.Example"],
    )
    assert body["legal_name"] == "Busan Textile Co., Ltd."
    assert body["country"] == "KR"
    assert body["default_currency"] == "USD"
    assert body["roles"] == ["customer", "consignee"]
    assert body["email_domains"] == ["busan-textile.example"]


@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"roles": []}, "roles"),
        ({"roles": ["pirate"]}, "roles"),
        ({"country": "Germany"}, "country"),
        ({"legal_name": ""}, "legal_name"),
        ({"email_domains": ["not a domain"]}, "email_domains"),
        ({"payment_terms_days": 999}, "payment_terms_days"),
        ({"default_currency": "EURO"}, "default_currency"),
        ({"credit_limit_amount": "5000"}, None),
        ({"unknown_field": 1}, "unknown_field"),
        ({"preferred_channel": "pigeon"}, "preferred_channel"),
    ],
)
async def test_create_validation_errors_are_422(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any], loc: str | None
) -> None:
    r = await client.post(URL, json=party(**overrides), headers=ws.headers())
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["type"].endswith("/validation")
    if loc:
        assert any(loc in e["loc"] for e in body["errors"])


async def test_credit_limit_with_currency_is_stored_exactly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = await create(client, ws, credit_limit_amount="125000.5", credit_limit_currency="EUR")
    assert body["credit_limit_amount"] == "125000.5000"
    assert body["credit_limit_currency"] == "EUR"


async def test_get_returns_detail_with_children_and_etag(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws)
    await client.post(
        f"{URL}/{p['id']}/contacts",
        json={"name": "Anna Synthetic", "email": "anna@rhein-chemie.example", "is_primary": True},
        headers=ws.headers(),
    )
    await client.post(
        f"{URL}/{p['id']}/addresses",
        json={"kind": "billing", "line1": "1 Synthetic Str", "city": "Hamburg", "country": "DE"},
        headers=ws.headers(),
    )
    r = await client.get(f"{URL}/{p['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"1"'
    body = r.json()
    assert [c["name"] for c in body["contacts"]] == ["Anna Synthetic"]
    assert [a["city"] for a in body["addresses"]] == ["Hamburg"]


async def test_get_unknown_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers())
    assert r.status_code == 404
    assert r.json()["detail"] == "Party not found."


async def test_get_with_bad_uuid_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (await client.get(f"{URL}/not-a-uuid", headers=ws.headers())).status_code == 422


# ---------------------------------------------------------------- list / search / pagination


async def test_list_paginates_with_opaque_cursor(client: httpx.AsyncClient, ws: Workspace) -> None:
    names = [f"Synthetic Party {i:02d}" for i in range(7)]
    for n in names:
        await create(client, ws, legal_name=n)
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(URL, params=params, headers=ws.headers())).json()
        seen += [p["legal_name"] for p in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(names)
    assert pages == 3


async def test_list_rejects_a_tampered_cursor(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(URL, params={"cursor": "garbage"}, headers=ws.headers())
    assert r.status_code == 400
    assert r.json()["type"].endswith("/bad-request")


async def test_list_filters_by_role_country_and_search(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await create(
        client, ws, legal_name="Al Noor Foodstuff Synthetic", roles=["customer"], country="AE"
    )
    await create(
        client,
        ws,
        legal_name="BlueWave Logistics Synthetic",
        roles=["freight_forwarder"],
        country="IN",
    )
    await create(
        client, ws, legal_name="Gujarat Solvents Synthetic", roles=["supplier"], country="IN"
    )

    def names(resp: httpx.Response) -> set[str]:
        return {p["legal_name"] for p in resp.json()["items"]}

    h = ws.headers()
    assert names(await client.get(URL, params={"role": "supplier"}, headers=h)) == {
        "Gujarat Solvents Synthetic"
    }
    assert names(await client.get(URL, params={"country": "in"}, headers=h)) == {
        "BlueWave Logistics Synthetic",
        "Gujarat Solvents Synthetic",
    }
    assert names(await client.get(URL, params={"q": "bluewave"}, headers=h)) == {
        "BlueWave Logistics Synthetic"
    }
    # Trigram similarity catches small typos.
    assert "Gujarat Solvents Synthetic" in names(
        await client.get(URL, params={"q": "Gujrat Solvent"}, headers=h)
    )


async def test_inactive_parties_hidden_unless_asked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws, legal_name="Dormant Synthetic")
    await client.patch(
        f"{URL}/{p['id']}", json={"is_active": False}, headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    listed = {x["id"] for x in (await client.get(URL, headers=ws.headers())).json()["items"]}
    assert p["id"] not in listed
    listed = {
        x["id"]
        for x in (
            await client.get(URL, params={"include_inactive": True}, headers=ws.headers())
        ).json()["items"]
    }
    assert p["id"] in listed


# ---------------------------------------------------------------- update / delete (If-Match)


async def test_update_with_if_match_bumps_version(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    r = await client.patch(
        f"{URL}/{p['id']}",
        json={"payment_terms_days": 60, "roles": ["customer", "notify_party"]},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"2"'
    assert r.json()["payment_terms_days"] == 60
    assert r.json()["version"] == 2


async def test_update_without_if_match_is_428(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    r = await client.patch(f"{URL}/{p['id']}", json={"notes": "x"}, headers=ws.headers())
    assert r.status_code == 428


async def test_update_with_stale_version_is_412(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    h = {**ws.headers(), "If-Match": 'W/"1"'}
    assert (
        await client.patch(f"{URL}/{p['id']}", json={"notes": "first"}, headers=h)
    ).status_code == 200
    r = await client.patch(f"{URL}/{p['id']}", json={"notes": "second"}, headers=h)
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 2}


@pytest.mark.parametrize("bad", ['"x"', "1", "W/1", "*"])
async def test_update_with_malformed_if_match_is_412(
    client: httpx.AsyncClient, ws: Workspace, bad: str
) -> None:
    p = await create(client, ws)
    r = await client.patch(
        f"{URL}/{p['id']}", json={"notes": "x"}, headers={**ws.headers(), "If-Match": bad}
    )
    assert r.status_code == 412


async def test_update_cannot_null_required_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    r = await client.patch(
        f"{URL}/{p['id']}", json={"legal_name": None}, headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert r.status_code == 422


async def test_delete_archives_and_hides_the_party(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws)
    r = await client.delete(f"{URL}/{p['id']}", headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 204
    # Archived, not deleted (ADR 0074): still readable by id, hidden from lists.
    got = await client.get(f"{URL}/{p['id']}", headers=ws.headers())
    assert got.status_code == 200
    assert got.json()["archived_at"] is not None
    ids = {
        x["id"]
        for x in (
            await client.get(URL, params={"include_inactive": True}, headers=ws.headers())
        ).json()["items"]
    }
    assert p["id"] not in ids


# ---------------------------------------------------------------- idempotency


async def test_idempotent_create_replays_the_first_result(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = {**ws.headers(), "Idempotency-Key": "create-rhein-1"}
    first = await client.post(URL, json=party(legal_name="Idem Synthetic"), headers=h)
    second = await client.post(URL, json=party(legal_name="Idem Synthetic"), headers=h)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    listed = (await client.get(URL, params={"q": "Idem Synthetic"}, headers=ws.headers())).json()
    assert len(listed["items"]) == 1


async def test_idempotency_key_reused_with_other_body_is_409(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = {**ws.headers(), "Idempotency-Key": "create-x"}
    assert (await client.post(URL, json=party(legal_name="One"), headers=h)).status_code == 201
    r = await client.post(URL, json=party(legal_name="Two"), headers=h)
    assert r.status_code == 409


async def test_idempotency_keys_are_per_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    a = await client.post(
        URL, json=party(legal_name="Same Key A"), headers={**ws.headers(), "Idempotency-Key": "k1"}
    )
    b = await client.post(
        URL,
        json=party(legal_name="Same Key B"),
        headers={**other_ws.headers(), "Idempotency-Key": "k1"},
    )
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


# ---------------------------------------------------------------- permissions


async def test_viewer_can_read_but_not_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{p['id']}", headers=viewer)).status_code == 200
    r = await client.post(URL, json=party(), headers=viewer)
    assert r.status_code == 403
    assert r.json()["type"].endswith("/forbidden")
    r = await client.patch(
        f"{URL}/{p['id']}", json={"notes": "x"}, headers={**viewer, "If-Match": 'W/"1"'}
    )
    assert r.status_code == 403


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPS])
async def test_admin_and_ops_can_write(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    headers = await ws.add_member(role)
    assert (await client.post(URL, json=party(), headers=headers)).status_code == 201


async def test_finance_cannot_edit_master_data(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.get(URL, headers=finance)).status_code == 200
    assert (await client.post(URL, json=party(), headers=finance)).status_code == 403


# ---------------------------------------------------------------- tenant isolation


async def test_other_tenant_cannot_see_or_touch_a_party(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await create(client, ws, legal_name="Tenant A Only Synthetic")
    b = other_ws.headers()
    assert (await client.get(f"{URL}/{p['id']}", headers=b)).status_code == 404
    assert (
        await client.patch(
            f"{URL}/{p['id']}", json={"notes": "x"}, headers={**b, "If-Match": 'W/"1"'}
        )
    ).status_code == 404
    assert (
        await client.delete(f"{URL}/{p['id']}", headers={**b, "If-Match": 'W/"1"'})
    ).status_code == 404
    assert (
        await client.post(
            f"{URL}/{p['id']}/contacts", json={"name": "X", "email": "x@x.example"}, headers=b
        )
    ).status_code == 404
    listed = (await client.get(URL, params={"q": "Tenant A Only"}, headers=b)).json()["items"]
    assert listed == []


# ---------------------------------------------------------------- contacts and addresses


async def test_contact_crud_and_single_primary(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    base = f"{URL}/{p['id']}/contacts"
    h = ws.headers()
    c1 = (
        await client.post(
            base, json={"name": "Ravi", "whatsapp": "+919800000001", "is_primary": True}, headers=h
        )
    ).json()
    c2 = (
        await client.post(
            base,
            json={"name": "Meera", "email": "meera@example.test", "is_primary": True},
            headers=h,
        )
    ).json()
    contacts = (await client.get(base, headers=h)).json()
    assert [c["name"] for c in contacts if c["is_primary"]] == ["Meera"]

    r = await client.patch(
        f"{base}/{c1['id']}", json={"preferred_channel": "whatsapp", "title": "Ops lead"}, headers=h
    )
    assert r.status_code == 200
    assert r.json()["preferred_channel"] == "whatsapp"

    assert (await client.delete(f"{base}/{c2['id']}", headers=h)).status_code == 204
    assert [c["name"] for c in (await client.get(base, headers=h)).json()] == ["Ravi"]
    assert (
        await client.patch(f"{base}/{c2['id']}", json={"title": "x"}, headers=h)
    ).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"name": "No Way To Reach"},
        {"name": "Bad Phone", "phone": "98000 00001"},
        {"name": "Bad Email", "email": "not-an-email"},
    ],
)
async def test_contact_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]
) -> None:
    p = await create(client, ws)
    assert (
        await client.post(f"{URL}/{p['id']}/contacts", json=body, headers=ws.headers())
    ).status_code == 422


async def test_address_default_is_unique_per_kind(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    base = f"{URL}/{p['id']}/addresses"
    h = ws.headers()
    a = {"line1": "1 Synthetic Road", "city": "Mumbai", "country": "IN"}
    first = (
        await client.post(base, json={**a, "kind": "shipping", "is_default": True}, headers=h)
    ).json()
    await client.post(base, json={**a, "kind": "billing", "is_default": True}, headers=h)
    second = (
        await client.post(base, json={**a, "kind": "shipping", "is_default": True}, headers=h)
    ).json()
    rows = {x["id"]: x for x in (await client.get(base, headers=h)).json()}
    assert rows[second["id"]]["is_default"] is True
    assert rows[first["id"]]["is_default"] is False
    assert sum(1 for x in rows.values() if x["kind"] == "billing" and x["is_default"]) == 1

    r = await client.patch(f"{base}/{first['id']}", json={"is_default": True}, headers=h)
    assert r.status_code == 200
    rows = {x["id"]: x for x in (await client.get(base, headers=h)).json()}
    assert rows[first["id"]]["is_default"]
    assert not rows[second["id"]]["is_default"]
    assert (await client.delete(f"{base}/{first['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{base}/{first['id']}", headers=h)).status_code == 404


@pytest.mark.parametrize(
    ("child", "body"),
    [
        (
            "addresses",
            {"kind": "billing", "line1": "1 Synthetic Rd", "city": "Mumbai", "country": "IN"},
        ),
        ("contacts", {"name": "Ravi", "email": "ravi@example.test"}),
    ],
)
async def test_one_address_or_contact_is_read_within_its_party(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    child: str,
    body: dict[str, Any],
) -> None:
    p, other_party = (
        await create(client, ws),
        await create(client, ws, legal_name="Other Party Synthetic Ltd"),
    )
    h = ws.headers()
    created = await client.post(f"{URL}/{p['id']}/{child}", json=body, headers=h)
    assert created.status_code == 201, created.text
    row = created.json()
    one = f"{URL}/{p['id']}/{child}/{row['id']}"

    r = await client.get(one, headers=await ws.add_member(Role.VIEWER))
    assert r.status_code == 200
    assert r.json() == row
    # Not under another party, not from another workspace, not for an unknown id.
    wrong_party = f"{URL}/{other_party['id']}/{child}/{row['id']}"
    assert (await client.get(wrong_party, headers=h)).status_code == 404
    assert (await client.get(one, headers=other_ws.headers())).status_code == 404
    unknown = f"{URL}/{p['id']}/{child}/{uuid.uuid4()}"
    assert (await client.get(unknown, headers=h)).status_code == 404
    # Archived rows leave the record's reads like they leave its list.
    assert (await client.delete(one, headers=h)).status_code == 204
    assert (await client.get(one, headers=h)).status_code == 404


# ---------------------------------------------------------------- audit and activity


async def test_writes_leave_audit_entries_and_events(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws, legal_name="Audited Synthetic")
    await client.patch(
        f"{URL}/{p['id']}",
        json={"payment_terms_days": 30},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    audit = (
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    ).json()["items"]
    assert [e["action"] for e in audit] == ["update", "create"]
    assert audit[0]["changes"] == {"payment_terms_days": {"from": 45, "to": 30}}
    assert audit[0]["actor_id"] == str(ws.owner_id)
    assert audit[0]["actor_type"] == "human"

    events = (
        await client.get("/api/v1/activity", params={"subject_id": p["id"]}, headers=ws.headers())
    ).json()["items"]
    assert [e["type"] for e in events] == ["party.updated", "party.created"]


async def test_no_op_update_writes_no_audit_change(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws)
    await client.patch(
        f"{URL}/{p['id']}",
        json={"payment_terms_days": 45},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    audit = (
        await client.get("/api/v1/audit", params={"subject_id": p["id"]}, headers=ws.headers())
    ).json()["items"]
    assert [e["action"] for e in audit] == ["create"]


async def test_viewer_cannot_read_audit_log(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get("/api/v1/audit", headers=viewer)).status_code == 403


async def test_cursor_with_wrong_value_types_is_400(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from app.core.pagination import encode_cursor

    forged = encode_cursor((12345, uuid.uuid4()))  # parties sort by (legal_name: str, id)
    r = await client.get(URL, params={"cursor": forged}, headers=ws.headers())
    assert r.status_code == 400
