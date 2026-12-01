"""Price lists over HTTP (PRL-01..04, ADR 0083): CRUD with numbering, buyers, the grid save, bulk
changes, clone, archive and restore, concurrency, idempotency and roles."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.products.support import (
    API,
    LISTS,
    PRODUCTS,
    code,
    line,
    match,
    ok,
    packing,
    party,
    price_list,
    product,
    save_lines,
)

pytestmark = pytest.mark.asyncio


async def test_create_numbers_and_reads_back(client: httpx.AsyncClient, ws: Workspace) -> None:
    buyer = await party(client, ws)
    r = await client.post(
        LISTS,
        json={
            "name": "Europe CIF 2026",
            "currency": "eur",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "valid_from": "2026-01-01",
            "valid_to": "2026-06-30",
            "buyer_ids": [buyer["id"], buyer["id"]],
            "countries": ["de", "NL", "DE"],
        },
        headers=ws.headers(),
    )
    pl = await ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert pl["ref"].startswith("PRL-")
    assert (pl["status"], pl["status_label"], pl["currency"]) == ("draft", "Draft", "EUR")
    assert pl["countries"] == ["DE", "NL"]
    assert [b["id"] for b in pl["buyers"]] == [buyer["id"]]
    assert (pl["lines"], pl["line_count"]) == ([], 0)
    second = await price_list(client, ws)
    assert second["ref"] != pl["ref"]
    page = await ok(await client.get(LISTS, headers=ws.headers()))
    assert [i["name"] for i in page["items"]] == ["Europe CIF 2026", "General FOB 2026"]


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x", "currency": "XAU"},
        {"name": "x", "currency": "USD", "valid_from": "2026-02-01", "valid_to": "2026-01-01"},
        {"name": "x", "currency": "USD", "incoterm": "FOO"},
        {"name": "", "currency": "USD"},
        {"name": "x", "currency": "USD", "status": "active"},
    ],
)
async def test_create_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]
) -> None:
    assert (await client.post(LISTS, json=body, headers=ws.headers())).status_code == 422


async def test_unknown_or_archived_buyers_are_refused(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await party(client, other_ws)
    r = await client.post(
        LISTS,
        json={"name": "x", "currency": "USD", "buyer_ids": [theirs["id"]]},
        headers=ws.headers(),
    )
    assert (r.status_code, code(r)) == (422, "buyer_unknown")
    mine = await party(client, ws)
    await ok(
        await client.delete(f"{API}/parties/{mine['id']}", headers={**ws.headers(), **match(1)}),
        204,
    )
    r = await client.post(
        LISTS,
        json={"name": "x", "currency": "USD", "buyer_ids": [mine["id"]]},
        headers=ws.headers(),
    )
    assert (r.status_code, code(r)) == (422, "buyer_archived")


async def test_grid_save_with_breaks_packings_and_units(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    d = await packing(client, ws, p["id"])
    pl = await price_list(client, ws)
    saved = await save_lines(
        client,
        ws,
        pl,
        [
            line(p["id"], "1.2500", moq="500", breaks=[
                {"min_quantity": "5000", "unit_price": "1.1000"},
                {"min_quantity": "1000", "unit_price": "1.2000"},
            ]),
            line(p["id"], "200.0000", packing_id=d["id"], unit="KGM", notes="per drum basis"),
            line(p["id"], "1250.0000", unit="TNE"),
        ],
    )  # fmt: skip
    assert (saved["version"], saved["line_count"]) == (2, 3)
    first = saved["lines"][0]
    assert (first["sku"], first["unit"], first["moq"], first["unit_price"]) == (
        p["sku"],
        "KGM",
        "500.0000",
        "1.2500",
    )
    assert [b["min_quantity"] for b in first["breaks"]] == ["1000.0000", "5000.0000"]
    assert saved["lines"][1]["packing_name"] == "200 L drum"
    # A second save replaces the grid; history names what changed.
    again = await save_lines(client, ws, saved, [line(p["id"], "1.3000")])
    assert again["line_count"] == 1
    history = await ok(
        await client.get(
            f"{API}/audit", params={"subject_type": "price_list", "subject_id": pl["id"]},
            headers=ws.headers(),
        )
    )  # fmt: skip
    fields = {d["field"] for e in history["items"] for d in e.get("diffs", [])}
    assert f"line.{p['sku']}/KGM" in fields
    assert "lines.count" in fields


async def _put(
    client: httpx.AsyncClient, ws: Workspace, pl: dict[str, Any], lines: list[dict[str, Any]]
) -> httpx.Response:
    return await client.put(
        f"{LISTS}/{pl['id']}/lines",
        json={"lines": lines},
        headers={**ws.headers(), **match(pl["version"])},
    )


async def test_grid_save_refusals(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    other_product = await product(client, ws)
    d = await packing(client, ws, other_product["id"])
    theirs = await product(client, other_ws)
    pl = await price_list(client, ws)
    cases = [
        ([line(theirs["id"])], "product_unknown"),
        ([line(p["id"], packing_id=d["id"])], "packing_unknown"),
        ([line(p["id"], unit="C62")], "unit_not_convertible"),
        ([line(p["id"]), line(p["id"], "2")], "line_duplicate"),
    ]
    for lines, error in cases:
        r = await _put(client, ws, pl, lines)
        assert (r.status_code, code(r)) == (422, error), error
    archived = await product(client, ws)
    await ok(
        await client.delete(f"{PRODUCTS}/{archived['id']}", headers={**ws.headers(), **match(1)}),
        204,
    )
    r = await _put(client, ws, pl, [line(archived["id"])])
    assert (r.status_code, code(r)) == (422, "product_archived")
    # Schema-level: breaks at or below the MOQ, duplicate breaks, floats.
    for bad in (
        line(p["id"], moq="1000", breaks=[{"min_quantity": "1000", "unit_price": "1"}]),
        line(p["id"], breaks=[{"min_quantity": "10", "unit_price": "1"}] * 2),
        {"product_id": p["id"], "unit_price": 1.25},
        line(p["id"], "-1"),
    ):
        assert (await _put(client, ws, pl, [bad])).status_code == 422
    unchanged = await ok(await client.get(f"{LISTS}/{pl['id']}", headers=ws.headers()))
    assert (unchanged["version"], unchanged["line_count"]) == (1, 0)


async def test_activation_currency_and_concurrency_rules(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    pl = await price_list(client, ws)
    h = ws.headers()
    url = f"{LISTS}/{pl['id']}"
    r = await client.patch(url, json={"status": "active"}, headers={**h, **match(1)})
    assert (r.status_code, code(r)) == (409, "price_list_empty")
    assert (await client.patch(url, json={"name": "x"}, headers=h)).status_code == 428
    assert (
        await client.patch(url, json={"name": "x"}, headers={**h, **match(9)})
    ).status_code == 412
    changed = await ok(await client.patch(url, json={"currency": "EUR"}, headers={**h, **match(1)}))
    assert changed["currency"] == "EUR"
    saved = await save_lines(client, ws, changed, [line(p["id"])])
    r = await client.patch(url, json={"currency": "USD"}, headers={**h, **match(saved["version"])})
    assert (r.status_code, code(r)) == (409, "currency_has_lines")
    r = await client.patch(
        url, json={"valid_from": "2027-01-01"}, headers={**h, **match(saved["version"])}
    )
    assert (r.status_code, code(r)) == (422, "validity_order")
    active = await ok(
        await client.patch(url, json={"status": "active"}, headers={**h, **match(saved["version"])})
    )
    assert active["status"] == "active"
    r = await client.put(f"{url}/lines", json={"lines": []}, headers=h)
    assert r.status_code == 428


async def test_idempotent_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = {**ws.headers(), "Idempotency-Key": f"pl-{uuid.uuid4().hex}"}
    body = {"name": "Once", "currency": "USD"}
    a = await ok(await client.post(LISTS, json=body, headers=h), 201)
    b = await ok(await client.post(LISTS, json=body, headers=h), 201)
    assert a["id"] == b["id"]
    r = await client.post(LISTS, json={"name": "Other", "currency": "USD"}, headers=h)
    assert r.status_code == 409


async def test_archive_restore_and_archived_is_read_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pl = await price_list(client, ws)
    h = ws.headers()
    url = f"{LISTS}/{pl['id']}"
    await ok(await client.delete(url, headers={**h, **match(1)}), 204)
    archived = await ok(await client.get(url, headers=h))
    assert archived["archived_at"] is not None
    assert (await ok(await client.get(LISTS, headers=h)))["items"] == []
    shown = await ok(await client.get(LISTS, params={"include_archived": "true"}, headers=h))
    assert [i["id"] for i in shown["items"]] == [pl["id"]]
    for method, path, body in (
        ("PATCH", url, {"name": "x"}),
        ("PUT", f"{url}/lines", {"lines": []}),
        ("POST", f"{url}/bulk-update", {"method": "percent", "value": "5"}),
        ("DELETE", url, None),
    ):
        r = await client.request(method, path, json=body, headers={**h, **match(2)})
        assert (r.status_code, code(r)) == (409, "subject_archived"), path
    sales = await ws.add_member(Role.SALES)
    assert (await client.post(f"{url}/restore", headers=sales)).status_code == 403
    restored = await ok(await client.post(f"{url}/restore", headers=h))
    assert (restored["archived_at"], restored["version"]) == (None, 3)
    assert (await client.post(f"{url}/restore", headers=h)).status_code == 400


async def test_bulk_update_preview_then_apply_with_rounding(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await product(client, ws)
    b = await product(client, ws, category="agri")
    pl = await price_list(client, ws)
    saved = await save_lines(
        client, ws, pl,
        [line(a["id"], "12.5000", breaks=[{"min_quantity": "100", "unit_price": "12.0000"}]),
         line(b["id"], "3.3300")],
    )  # fmt: skip
    url = f"{LISTS}/{pl['id']}/bulk-update"
    h = ws.headers()
    body = {"method": "percent", "value": "5", "rounding": {"step": "0.05"}, "preview": True}
    preview = await ok(await client.post(url, json=body, headers=h))
    assert preview["applied"] is False
    assert [(c["old_price"], c["new_price"]) for c in preview["changes"]] == [
        ("12.5000", "13.1500"),
        ("12.0000", "12.6000"),
        ("3.3300", "3.5000"),
    ]
    unchanged = await ok(await client.get(f"{LISTS}/{pl['id']}", headers=h))
    assert unchanged["version"] == saved["version"]
    body = {"method": "amount", "value": "-0.50", "category": "chemicals", "include_breaks": False}
    assert (await client.post(url, json=body, headers=h)).status_code == 428
    applied = await ok(await client.post(url, json=body, headers={**h, **match(saved["version"])}))
    assert applied["applied"] is True
    assert [(c["sku"], c["new_price"]) for c in applied["changes"]] == [(a["sku"], "12.0000")]
    detail = await ok(await client.get(f"{LISTS}/{pl['id']}", headers=h))
    assert detail["version"] == saved["version"] + 1
    assert [x["unit_price"] for x in detail["lines"]] == ["12.0000", "3.3300"]
    assert detail["lines"][0]["breaks"][0]["unit_price"] == "12.0000"


async def test_bulk_update_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    pl = await price_list(client, ws)
    saved = await save_lines(client, ws, pl, [line(p["id"], "1.0000")])
    url = f"{LISTS}/{pl['id']}/bulk-update"
    h = {**ws.headers(), **match(saved["version"])}
    r = await client.post(url, json={"method": "amount", "value": "-2"}, headers=h)
    assert (r.status_code, code(r)) == (422, "price_negative")
    r = await client.post(
        url, json={"method": "percent", "value": "5", "product_ids": [str(uuid.uuid4())]}, headers=h
    )
    assert (r.status_code, code(r)) == (422, "nothing_matched")
    for bad in ({"method": "percent", "value": "-100"}, {"method": "percent", "value": "0"}):
        assert (await client.post(url, json=bad, headers=h)).status_code == 422


async def test_clone_into_another_currency(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    gone = await product(client, ws)
    buyer = await party(client, ws)
    pl = await price_list(client, ws, buyer_ids=[buyer["id"]])
    await save_lines(
        client, ws, pl,
        [line(p["id"], "1.2500", breaks=[{"min_quantity": "1000", "unit_price": "1.2000"}]),
         line(gone["id"], "9.0000")],
    )  # fmt: skip
    await ok(
        await client.delete(f"{PRODUCTS}/{gone['id']}", headers={**ws.headers(), **match(1)}), 204
    )
    url = f"{LISTS}/{pl['id']}/clone"
    h = ws.headers()
    r = await client.post(url, json={"name": "EUR copy", "currency": "EUR"}, headers=h)
    assert (r.status_code, code(r)) == (422, "rate_required")
    r = await client.post(url, json={"name": "same", "exchange_rate": "1.1"}, headers=h)
    assert (r.status_code, code(r)) == (422, "rate_not_needed")
    # A new start after the source's end is refused before anything is written.
    r = await client.post(url, json={"name": "late", "valid_from": "2027-01-01"}, headers=h)
    assert (r.status_code, code(r)) == (422, "validity_order")
    key = {**h, "Idempotency-Key": f"clone-{uuid.uuid4().hex}"}
    body = {
        "name": "EUR copy",
        "currency": "EUR",
        "exchange_rate": "0.92",
        "rounding": {"step": "0.01"},
        "valid_from": "2026-07-01",
        "copy_buyers": False,
    }
    r = await client.post(url, json=body, headers=key)
    clone = await ok(r, 201)
    assert r.headers["location"].endswith(clone["id"])
    assert (clone["status"], clone["currency"], clone["cloned_from_id"]) == (
        "draft",
        "EUR",
        pl["id"],
    )
    assert (clone["valid_from"], clone["valid_to"], clone["buyers"]) == (
        "2026-07-01",
        "2026-12-31",
        [],
    )
    assert [(x["sku"], x["unit_price"]) for x in clone["lines"]] == [(p["sku"], "1.1500")]
    assert clone["lines"][0]["breaks"][0]["unit_price"] == "1.1000"
    replay = await ok(await client.post(url, json=body, headers=key), 201)
    assert replay["id"] == clone["id"]
    same = await ok(await client.post(url, json={"name": "Copy"}, headers=h), 201)
    assert [b["id"] for b in same["buyers"]] == [buyer["id"]]
    assert same["lines"][0]["unit_price"] == "1.2500"


async def test_list_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    buyer = await party(client, ws)
    a = await price_list(client, ws, name="Alpha", buyer_ids=[buyer["id"]])
    await save_lines(client, ws, a, [line(p["id"])], activate=True)
    await price_list(client, ws, name="Beta", currency="EUR")
    h = ws.headers()

    async def names(**params: str) -> list[str]:
        page = await ok(await client.get(LISTS, params=params, headers=h))
        return [i["name"] for i in page["items"]]

    assert await names(status="active") == ["Alpha"]
    assert await names(currency="eur") == ["Beta"]
    assert await names(q="alp") == ["Alpha"]
    assert await names(buyer=buyer["id"]) == ["Alpha"]
    assert await names(product=p["id"]) == ["Alpha"]
    page = await ok(await client.get(LISTS, params={"limit": "1"}, headers=h))
    assert page["next_cursor"] is not None
    sales = await ws.add_member(Role.SALES)
    assert (
        await client.get(LISTS, params={"include_archived": "true"}, headers=sales)
    ).status_code == 403


async def test_roles_and_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    pl = await price_list(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.get(f"{LISTS}/{pl['id']}", headers=viewer)).status_code == 200
    for headers in (viewer, finance):
        assert (
            await client.post(LISTS, json={"name": "x", "currency": "USD"}, headers=headers)
        ).status_code == 403
        r = await client.patch(
            f"{LISTS}/{pl['id']}", json={"name": "x"}, headers={**headers, **match(1)}
        )
        assert r.status_code == 403
    other = other_ws.headers()
    assert (await client.get(f"{LISTS}/{pl['id']}", headers=other)).status_code == 404
    r = await client.patch(f"{LISTS}/{pl['id']}", json={"name": "x"}, headers={**other, **match(1)})
    assert r.status_code == 404
    assert (await ok(await client.get(LISTS, headers=other)))["items"] == []


async def test_price_list_is_a_record_subject(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Comments, tasks, lookup and search work on price lists (ADR 0075)."""
    pl = await price_list(client, ws, name="Subject Test List")
    h = ws.headers()
    await ok(
        await client.post(
            f"{API}/comments",
            json={"subject_type": "price_list", "subject_id": pl["id"], "body": "Check Q3 rates"},
            headers=h,
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/tasks",
            json={"subject_type": "price_list", "subject_id": pl["id"], "title": "Review prices"},
            headers=h,
        ),
        201,
    )
    found = await ok(await client.get(f"{API}/lookup", params={"ref": pl["ref"]}, headers=h))
    assert [(m["subject_type"], m["subject_id"]) for m in found["matches"]] == [
        ("price_list", pl["id"])
    ]
    hits = await ok(await client.get(f"{API}/search", params={"q": "Subject Test"}, headers=h))
    assert any(i["subject_id"] == pl["id"] for i in hits["items"])
