"""The bank's own view of an export shipping bill (#884, RLS-01): create and replace through `PUT`
(If-Match on replace), audit + event, the same body writing nothing, the errors, the two new
countdown row fields, closed-but-bank-open bills staying listed, the `differs` filter, isolation,
entity scope, permissions and a flat query count. All data is synthetic. Today is 2026-12-01
(frozen)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.money_support import get, note, rows
from tests.integration.payments.support import API, NOW, if_match, ok
from tests.integration.payments.test_export_proceeds_api import (
    DECLARATIONS,
    _bill,
    _ids,
    _list,
    _row,
    _sb,
    _shipment,
)
from tests.integration.test_query_counts import counting
from tests.openapi_spec import openapi_spec

URL = f"{API}/export-proceeds"
BODY = {"bank_status": "open", "confirmed_on": "2026-11-28", "note": "Bank outstanding list"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _url(declaration_id: str) -> str:
    return f"{URL}/{declaration_id}/bank-confirmation"


async def _put(
    client: httpx.AsyncClient,
    ws: Workspace,
    declaration_id: str,
    body: dict[str, Any] | None = None,
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = headers or ws.headers()
    if version is not None:
        h = if_match(h, version)
    return await client.put(_url(declaration_id), json=body or BODY, headers=h)


async def _stored(ws: Workspace, declaration_id: str) -> int:
    (row,) = await rows(
        ws,
        "SELECT count(*) FROM proceeds_bank_confirmations WHERE customs_declaration_id = :id",
        id=uuid.UUID(declaration_id),
    )
    return int(row[0])


async def _audits(ws: Workspace, subject_id: str) -> list[Any]:
    return await rows(
        ws,
        "SELECT action, summary, changes FROM audit_log WHERE subject_type ="
        " 'proceeds_bank_confirmation' AND subject_id = :id ORDER BY created_at, id",
        id=uuid.UUID(subject_id),
    )


async def _events(ws: Workspace) -> list[Any]:
    return await rows(
        ws,
        "SELECT payload FROM domain_events WHERE type = 'export_proceeds.bank_confirmed'"
        " ORDER BY created_at, id",
    )


async def _confirmation_id(ws: Workspace, declaration_id: str) -> str:
    (row,) = await rows(
        ws,
        "SELECT id FROM proceeds_bank_confirmations WHERE customs_declaration_id = :id",
        id=uuid.UUID(declaration_id),
    )
    return str(row[0])


async def _closed_bill(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """A bill our records close: its only invoice fully credited (nothing outstanding)."""
    made = await _bill(client, ws, amount="500.00")
    await note(client, ws, made["invoice"]["id"], "credit", "500.00")
    return made


# ---------------------------------------------------------------- AC1: create and replace


async def test_create_then_replace(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws)
    sb = made["sb"]["id"]
    r = await _put(client, ws, sb)
    created = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert (created["declaration_id"], created["bank_status"], created["confirmed_on"]) == (
        sb,
        "open",
        "2026-11-28",
    )
    assert (created["note"], created["version"]) == ("Bank outstanding list", 1)
    assert created["updated_by"] is not None
    cid = await _confirmation_id(ws, sb)
    ((action, summary, changes),) = await _audits(ws, cid)
    number = made["sb"]["number"]
    assert action == "create"
    assert summary == f"Bank shows shipping bill {number} open (checked 28 Nov 2026)"
    assert changes["bank_status"] == {"from": None, "to": "open"}
    ((payload,),) = await _events(ws)
    assert payload["declaration_id"] == sb
    assert (payload["bank_status"], payload["confirmed_on"]) == ("open", "2026-11-28")
    assert payload["label"]

    # Replace with the current If-Match; an older date is allowed (a correction).
    body = {"bank_status": "closed", "confirmed_on": "2026-11-20", "note": None}
    r = await _put(client, ws, sb, body, version=1)
    replaced = ok(r, 200)
    assert r.headers["ETag"] == 'W/"2"'
    assert (replaced["bank_status"], replaced["confirmed_on"], replaced["version"]) == (
        "closed",
        "2026-11-20",
        2,
    )
    assert replaced["note"] is None
    audits = await _audits(ws, cid)
    assert [a[0] for a in audits] == ["create", "update"]
    assert audits[1][1] == f"Bank shows shipping bill {number} closed (checked 20 Nov 2026)"
    assert audits[1][2] == {
        "bank_status": {"from": "open", "to": "closed"},
        "confirmed_on": {"from": "2026-11-28", "to": "2026-11-20"},
        "note": {"from": "Bank outstanding list", "to": None},
    }
    assert [e[0]["bank_status"] for e in await _events(ws)] == ["open", "closed"]
    assert await _stored(ws, sb) == 1


async def test_same_body_writes_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws)
    sb = made["sb"]["id"]
    ok(await _put(client, ws, sb), 201)
    r = await _put(client, ws, sb, version=1)
    again = ok(r, 200)
    assert (again["version"], r.headers["ETag"]) == (1, 'W/"1"')
    cid = await _confirmation_id(ws, sb)
    assert [a[0] for a in await _audits(ws, cid)] == ["create"]
    assert len(await _events(ws)) == 1


async def test_get_confirmation(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws)
    sb = made["sb"]["id"]
    put = ok(await _put(client, ws, sb), 201)
    r = await client.get(_url(sb), headers=ws.headers())
    assert ok(r) == put
    assert r.headers["ETag"] == 'W/"1"'
    # A confirmation dated today is accepted.
    today = {"bank_status": "open", "confirmed_on": "2026-12-01"}
    assert ok(await _put(client, ws, sb, today, version=1))["confirmed_on"] == "2026-12-01"


# ---------------------------------------------------------------- AC2: errors


ERROR_CASES = [
    "missing",
    "import",
    "draft",
    "cancelled",
    "other_tenant",
    "other_entity",
    "bank_confirmation_date",
    "if_match_missing",
    "if_match_stale",
    "bank_confirmation_not_found",
    "bad_status",
    "note_too_long",
]


@pytest.mark.parametrize("case", ERROR_CASES, ids=ERROR_CASES)
async def test_errors(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: Any, case: str
) -> None:
    store = ws  # whose table must stay as it was
    if case == "missing":
        sb = str(uuid.uuid4())
        r = await _put(client, ws, sb)
        expect: tuple[int, str | None] = (404, "shipping_bill_not_found")
    elif case == "import":
        sb = (await _bill(client, ws))["sb"]["id"]
        await rows(
            ws,
            "UPDATE customs_declarations SET trade_direction = 'import' WHERE id = :id"
            " RETURNING id",
            id=uuid.UUID(sb),
        )
        r = await _put(client, ws, sb)
        expect = (404, "shipping_bill_not_found")
    elif case == "draft":
        made = await _shipment(client, ws)
        sb = (await _sb(client, ws, made["shipment"]["id"], number=None, declaration_date=None))[
            "id"
        ]
        r = await _put(client, ws, sb)
        expect = (404, "shipping_bill_not_found")
    elif case == "cancelled":
        made = await _bill(client, ws)
        sb = made["sb"]["id"]
        ok(
            await client.post(
                f"{DECLARATIONS}/{sb}/transitions",
                json={"to": "cancelled", "reason": "Wrong invoice (synthetic)"},
                headers=if_match(ws.headers(), made["sb"]["version"]),
            )
        )
        r = await _put(client, ws, sb)
        expect = (404, "shipping_bill_not_found")
    elif case == "other_tenant":
        other = await make_workspace()
        store = other
        sb = (await _bill(client, other))["sb"]["id"]
        r = await _put(client, ws, sb)
        expect = (404, "shipping_bill_not_found")
    elif case == "other_entity":
        dxb = await dubai_entity(client, ws)
        sb = (await _bill(client, ws))["sb"]["id"]
        finance, member_id = await member_headers(client, ws, Role.FINANCE)
        ok(
            await client.put(
                f"{API}/workspace/members/{member_id}/entities",
                json={"entity_ids": [dxb["id"]]},
                headers=ws.headers(),
            )
        )
        r = await _put(client, ws, sb, headers=finance)
        expect = (404, "shipping_bill_not_found")
    elif case == "bank_confirmation_date":
        sb = (await _bill(client, ws))["sb"]["id"]
        r = await _put(client, ws, sb, {"bank_status": "open", "confirmed_on": "2026-12-02"})
        expect = (422, "bank_confirmation_date")
    elif case in ("if_match_missing", "if_match_stale"):
        sb = (await _bill(client, ws))["sb"]["id"]
        ok(await _put(client, ws, sb), 201)
        closed = {"bank_status": "closed", "confirmed_on": "2026-11-29"}
        stale = 7 if case == "if_match_stale" else None
        r = await _put(client, ws, sb, closed, version=stale)
        expect = (428, None) if case == "if_match_missing" else (412, None)
        assert r.status_code == expect[0], r.text
        # The first confirmation is unchanged.
        current = ok(await client.get(_url(sb), headers=ws.headers()))
        assert (current["bank_status"], current["version"]) == ("open", 1)
        assert await _stored(ws, sb) == 1
        return
    elif case == "bank_confirmation_not_found":
        sb = (await _bill(client, ws))["sb"]["id"]
        r = await client.get(_url(sb), headers=ws.headers())
        expect = (404, "bank_confirmation_not_found")
    elif case == "bad_status":
        sb = (await _bill(client, ws))["sb"]["id"]
        r = await _put(client, ws, sb, {"bank_status": "pending", "confirmed_on": "2026-11-28"})
        expect = (422, None)
    else:  # note_too_long
        sb = (await _bill(client, ws))["sb"]["id"]
        r = await _put(
            client, ws, sb, {"bank_status": "open", "confirmed_on": "2026-11-28", "note": "x" * 501}
        )
        expect = (422, None)
    assert r.status_code == expect[0], r.text
    if expect[1] is not None:
        assert r.json()["details"]["code"] == expect[1]
    assert await _stored(store, sb) == 0
    assert await _events(store) == []


# ---------------------------------------------------------------- AC3: row fields


async def test_row_shows_the_bank_view(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_closed = await _bill(client, ws)
    bank_open = await _bill(client, ws)
    none = await _bill(client, ws)
    ok(
        await _put(
            client,
            ws,
            bank_closed["sb"]["id"],
            {"bank_status": "closed", "confirmed_on": "2026-11-30"},
        ),
        201,
    )
    ok(await _put(client, ws, bank_open["sb"]["id"]), 201)
    page = await _list(client, ws)
    row = _row(page, bank_closed)
    assert (row["open"], row["differs_from_records"]) == (True, True)
    assert row["bank_confirmation"]["bank_status"] == "closed"
    assert row["bank_confirmation"]["confirmed_on"] == "2026-11-30"
    assert row["bank_confirmation"]["declaration_id"] == bank_closed["sb"]["id"]
    row = _row(page, bank_open)
    assert (row["open"], row["differs_from_records"]) == (True, False)
    assert row["bank_confirmation"]["bank_status"] == "open"
    row = _row(page, none)
    assert (row["bank_confirmation"], row["differs_from_records"]) == (None, False)


async def test_detail_shows_the_bank_view(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws)
    plain = await _bill(client, ws)
    sb = made["sb"]["id"]
    ok(await _put(client, ws, sb, {"bank_status": "closed", "confirmed_on": "2026-11-30"}), 201)
    detail = await get(client, f"{URL}/{sb}", ws.headers())
    assert detail["differs_from_records"] is True
    assert (detail["bank_confirmation"]["bank_status"], detail["bank_confirmation"]["version"]) == (
        "closed",
        1,
    )
    detail = await get(client, f"{URL}/{plain['sb']['id']}", ws.headers())
    assert (detail["bank_confirmation"], detail["differs_from_records"]) == (None, False)


# ---------------------------------------------------------------- AC4: closed but bank open


async def test_closed_but_bank_open_is_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _closed_bill(client, ws)
    quiet = await _closed_bill(client, ws)  # closed, bank shows closed: not listed
    sb = made["sb"]["id"]
    assert sb not in _ids(await _list(client, ws))
    ok(await _put(client, ws, sb), 201)
    ok(
        await _put(
            client, ws, quiet["sb"]["id"], {"bank_status": "closed", "confirmed_on": "2026-11-30"}
        ),
        201,
    )
    page = await _list(client, ws)
    assert quiet["sb"]["id"] not in _ids(page)
    row = _row(page, made)
    assert (row["open"], row["differs_from_records"], row["next_action"]) == (False, True, "none")
    assert (row["band"], row["missing_step"]) == ("ok", None)
    assert row["bank_confirmation"]["bank_status"] == "open"
    assert page["totals"] == [
        {"band": "ok", "count": 1, "outstanding": [{"currency": "USD", "amount": "0.0000"}]}
    ]
    # The detail says the same.
    detail = await get(client, f"{URL}/{sb}", ws.headers())
    assert (detail["open"], detail["differs_from_records"]) == (False, True)


async def test_differs_filter(client: httpx.AsyncClient, ws: Workspace) -> None:
    closed_bank_open = await _closed_bill(client, ws)
    open_bank_closed = await _bill(client, ws)
    open_bank_open = await _bill(client, ws)
    plain = await _bill(client, ws)
    ok(await _put(client, ws, closed_bank_open["sb"]["id"]), 201)
    ok(
        await _put(
            client,
            ws,
            open_bank_closed["sb"]["id"],
            {"bank_status": "closed", "confirmed_on": "2026-11-30"},
        ),
        201,
    )
    ok(await _put(client, ws, open_bank_open["sb"]["id"]), 201)
    differing = await _list(client, ws, "?differs=true")
    assert set(_ids(differing)) == {closed_bank_open["sb"]["id"], open_bank_closed["sb"]["id"]}
    assert all(r["differs_from_records"] for r in differing["items"])
    assert sum(t["count"] for t in differing["totals"]) == 2
    agreeing = await _list(client, ws, "?differs=false")
    assert set(_ids(agreeing)) == {open_bank_open["sb"]["id"], plain["sb"]["id"]}
    assert len(_ids(await _list(client, ws))) == 4


# ---------------------------------------------------------------- AC5: isolation, scope, roles


async def test_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: Any
) -> None:
    mine = await _bill(client, ws)
    sb = mine["sb"]["id"]
    ok(await _put(client, ws, sb), 201)
    other = await make_workspace()
    theirs = await _bill(client, other)
    r = await client.get(_url(sb), headers=other.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (404, "shipping_bill_not_found")
    r = await _put(client, other, sb, version=1)
    assert (r.status_code, r.json()["details"]["code"]) == (404, "shipping_bill_not_found")
    page = await _list(client, other)
    assert sb not in _ids(page)
    assert _row(page, theirs)["bank_confirmation"] is None
    assert await _stored(other, sb) == 0
    # Mine is untouched.
    assert ok(await client.get(_url(sb), headers=ws.headers()))["version"] == 1


async def test_entity_scope(client: httpx.AsyncClient, ws: Workspace) -> None:
    dxb = await dubai_entity(client, ws)
    home = await _bill(client, ws)
    dubai = await _bill(client, ws, entity_id=dxb["id"])
    ok(await _put(client, ws, home["sb"]["id"]), 201)
    finance, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    assert (await client.get(_url(home["sb"]["id"]), headers=finance)).status_code == 404
    r = await _put(client, ws, home["sb"]["id"], version=1, headers=finance)
    assert r.status_code == 404
    # Their own entity's bill: recorded with the declaration's entity.
    created = ok(await _put(client, ws, dubai["sb"]["id"], headers=finance), 201)
    assert created["bank_status"] == "open"
    (row,) = await rows(
        ws,
        "SELECT c.entity_id = d.entity_id FROM proceeds_bank_confirmations c"
        " JOIN customs_declarations d ON d.id = c.customs_declaration_id"
        " WHERE c.customs_declaration_id = :id",
        id=uuid.UUID(dubai["sb"]["id"]),
    )
    assert row[0] is True
    assert ok(await client.get(_url(dubai["sb"]["id"]), headers=finance))["version"] == 1


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPS, Role.VIEWER, Role.SALES])
async def test_permissions(client: httpx.AsyncClient, ws: Workspace, role: Role) -> None:
    made = await _bill(client, ws)
    sb = made["sb"]["id"]
    headers = await ws.add_member(role)
    assert (await _put(client, ws, sb, headers=headers)).status_code == 403
    assert await _stored(ws, sb) == 0
    ok(await _put(client, ws, sb), 201)
    got = await client.get(_url(sb), headers=headers)
    # Admins read finance but don't write it; the others read neither.
    assert got.status_code == (200 if role == Role.ADMIN else 403)
    finance = await ws.add_member(Role.FINANCE)
    replaced = await _put(
        client,
        ws,
        sb,
        {"bank_status": "closed", "confirmed_on": "2026-11-30"},
        version=1,
        headers=finance,
    )
    assert replaced.status_code == 200, replaced.text


# ---------------------------------------------------------------- AC6: flat queries


async def test_query_count_is_flat_with_confirmations(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    first = await _bill(client, ws, amount="1000.00", paid="100.00")
    ok(await _put(client, ws, first["sb"]["id"]), 201)
    with counting(api_engine) as few:
        r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 1
    for i in range(10):
        made = await _bill(client, ws, amount="1000.00", paid="100.00")
        if i % 2:
            body = {"bank_status": "closed", "confirmed_on": "2026-11-30"}
            ok(await _put(client, ws, made["sb"]["id"], body), 201)
    closed = await _closed_bill(client, ws)
    ok(await _put(client, ws, closed["sb"]["id"]), 201)
    with counting(api_engine) as many:
        r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 12
    assert len(many) == len(few), "\n".join(many)


# ---------------------------------------------------------------- AC7: the contract


def test_openapi_contract() -> None:
    spec = openapi_spec()
    item = spec["paths"]["/api/v1/export-proceeds/{declaration_id}/bank-confirmation"]
    for method, op_id in (
        ("put", "put_proceeds_bank_confirmation"),
        ("get", "get_proceeds_bank_confirmation"),
    ):
        op = item[method]
        assert (op["operationId"], op["tags"], op["x-screens"]) == (
            op_id,
            ["export-proceeds"],
            ["RLS-01"],
        )
    put = item["put"]["responses"]
    assert {"200", "201", "404", "412", "422", "428"} <= set(put)
    row = spec["components"]["schemas"]["ExportProceedsRow"]["properties"]
    assert {"bank_confirmation", "differs_from_records"} <= set(row)
    params = {p["name"] for p in spec["paths"]["/api/v1/export-proceeds"]["get"]["parameters"]}
    assert "differs" in params
