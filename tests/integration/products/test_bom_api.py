"""Bills of materials on products (#644, ADR 0730) over HTTP on the real database: revisions per
save, If-Match on the active revision, retire, component rules (self, cycles at any depth,
duplicates, unknown, archived, units), archived parent, tenant isolation and permissions."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.bom import ProductBom, ProductBomLine
from tests.integration.conftest import Workspace
from tests.integration.products.support import PRODUCTS, code, match, ok, product

pytestmark = pytest.mark.asyncio


def bom_url(product_id: str, tail: str = "") -> str:
    return f"{PRODUCTS}/{product_id}/bom{tail}"


def line(component: dict[str, Any], quantity: str = "2", unit: str | None = None, **kw: Any) -> Any:
    return {
        "component_product_id": component["id"],
        "quantity": quantity,
        "unit": unit or component["unit"],
        **kw,
    }


async def put(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    lines: list[dict[str, Any]],
    *,
    revision: int | None = None,
    headers: dict[str, str] | None = None,
    note: str | None = None,
) -> httpx.Response:
    h = dict(headers or ws.headers())
    if revision is not None:
        h.update(match(revision))
    return await client.put(bom_url(product_id), json={"note": note, "lines": lines}, headers=h)


async def save(
    client: httpx.AsyncClient,
    ws: Workspace,
    parent: dict[str, Any],
    components: list[dict[str, Any]],
    revision: int | None = None,
) -> dict[str, Any]:
    return await ok(
        await put(client, ws, parent["id"], [line(c) for c in components], revision=revision)
    )


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def events(ws: Workspace, subject_id: str, kind: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(
            DomainEvent.subject_id == uuid.UUID(subject_id), DomainEvent.type == kind
        )
        return list((await s.execute(stmt)).scalars())


async def audits(ws: Workspace, subject_id: str) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_id == uuid.UUID(subject_id))
        return list((await s.execute(stmt)).scalars())


async def stored(ws: Workspace, product_id: str) -> tuple[int, int]:
    """(revisions, lines) stored for the product."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        boms = list(
            (
                await s.execute(
                    select(ProductBom.id).where(ProductBom.product_id == uuid.UUID(product_id))
                )
            ).scalars()
        )
        lines = list(
            (
                await s.execute(select(ProductBomLine.id).where(ProductBomLine.bom_id.in_(boms)))
            ).scalars()
        )
        return len(boms), len(lines)


async def tote(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    return await product(client, ws, name="Cotton tote (synthetic)", category="other", unit="C62")


async def canvas(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    return await product(client, ws, name="Canvas 10 oz (synthetic)", category="other", unit="MTR")


async def rivet(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    return await product(client, ws, name="Rivet (synthetic)", category="other", unit="C62")


# ---------------------------------------------------------------- AC1


async def test_put_creates_revisions_and_keeps_old_ones(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    parent, fabric, trim = await tote(client, ws), await canvas(client, ws), await rivet(client, ws)
    r = await put(
        client,
        ws,
        parent["id"],
        [line(fabric, "0.25", scrap_pct="5"), line(trim, "2")],
        note="Cotton tote, 2026 spec",
    )
    first = await ok(r)
    assert r.headers["etag"] == 'W/"1"'
    assert (first["revision"], first["status"], first["ended_at"]) == (1, "active", None)
    assert first["note"] == "Cotton tote, 2026 spec"
    assert first["created_by"] is not None
    one, two = first["lines"]
    assert (one["line_no"], one["component_sku"], one["component_unit"]) == (
        1,
        fabric["sku"],
        "MTR",
    )
    assert (one["quantity"], one["unit"], one["scrap_pct"]) == ("0.250000", "MTR", "5.00")
    assert one["component_archived"] is False
    assert (two["line_no"], two["quantity"], two["scrap_pct"]) == (2, "2.000000", "0.00")

    got = await client.get(bom_url(parent["id"]), headers=ws.headers())
    assert got.headers["etag"] == 'W/"1"'
    assert (await ok(got))["lines"] == first["lines"]

    # Six decimals; a KGM line for a component kept in tonnes converts (fixed SI factor).
    resin = await product(client, ws, name="Resin (synthetic)", unit="TNE")
    r = await put(client, ws, parent["id"], [line(resin, "0.002500", unit="KGM")], revision=1)
    second = await ok(r)
    assert r.headers["etag"] == 'W/"2"'
    assert second["revision"] == 2
    assert second["lines"][0]["quantity"] == "0.002500"

    # Identical lines still make a new revision.
    third = await ok(
        await put(client, ws, parent["id"], [line(resin, "0.0025", unit="KGM")], revision=2)
    )
    assert third["revision"] == 3

    history = await ok(await client.get(bom_url(parent["id"], "/revisions"), headers=ws.headers()))
    assert [(b["revision"], b["status"]) for b in history["items"]] == [
        (3, "active"),
        (2, "superseded"),
        (1, "superseded"),
    ]
    assert all(b["ended_at"] is not None for b in history["items"][1:])
    oldest = history["items"][2]
    assert oldest["id"] == first["id"]
    assert oldest["lines"] == first["lines"]
    assert oldest["note"] == "Cotton tote, 2026 spec"


async def test_put_writes_audit_and_event(client: httpx.AsyncClient, ws: Workspace) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    first = await save(client, ws, parent, [fabric])
    second = await save(client, ws, parent, [fabric], revision=1)

    revised = sorted(
        (e.payload for e in await events(ws, parent["id"], "product.bom_revised")),
        key=lambda p: p["revision"],
    )
    assert revised == [
        {
            "product_id": parent["id"],
            "bom_id": first["id"],
            "revision": 1,
            "previous_bom_id": None,
        },
        {
            "product_id": parent["id"],
            "bom_id": second["id"],
            "revision": 2,
            "previous_bom_id": first["id"],
        },
    ]
    rows = [a for a in await audits(ws, parent["id"]) if a.subject_type == "product"]
    bom_rows = [a for a in rows if a.changes and "bom_revision" in a.changes]
    assert len(bom_rows) == 2
    assert all(a.action == "update" for a in bom_rows)
    assert sorted(
        (a.changes["bom_revision"]["from"] or 0, a.changes["bom_revision"]["to"]) for a in bom_rows
    ) == [(0, 1), (1, 2)]


# ---------------------------------------------------------------- AC2


async def test_if_match_required_once_a_bom_exists(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    await save(client, ws, parent, [fabric])  # the first save needs no If-Match

    r = await put(client, ws, parent["id"], [line(fabric, "3")])
    assert r.status_code == 428, r.text
    r = await put(client, ws, parent["id"], [line(fabric, "3")], revision=7)
    assert r.status_code == 412, r.text
    r = await client.delete(bom_url(parent["id"]), headers=ws.headers())
    assert r.status_code == 428, r.text
    r = await client.delete(bom_url(parent["id"]), headers={**ws.headers(), **match(2)})
    assert r.status_code == 412, r.text
    assert await stored(ws, parent["id"]) == (1, 1)

    await save(client, ws, parent, [fabric], revision=1)
    r = await put(client, ws, parent["id"], [line(fabric, "3")], revision=1)  # stale now
    assert r.status_code == 412, r.text


async def test_delete_retires_the_active_revision(client: httpx.AsyncClient, ws: Workspace) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    made = await save(client, ws, parent, [fabric])
    r = await client.delete(bom_url(parent["id"]), headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text

    r = await client.get(bom_url(parent["id"]), headers=ws.headers())
    assert r.status_code == 404, r.text
    assert code(r) == "bom_not_found"
    r = await client.delete(bom_url(parent["id"]), headers={**ws.headers(), **match(1)})
    assert r.status_code == 404, r.text
    assert code(r) == "bom_not_found"

    retired = [e.payload for e in await events(ws, parent["id"], "product.bom_retired")]
    assert retired == [{"product_id": parent["id"], "bom_id": made["id"], "revision": 1}]
    history = await ok(await client.get(bom_url(parent["id"], "/revisions"), headers=ws.headers()))
    [only] = history["items"]
    assert (only["status"], only["lines"]) == ("retired", made["lines"])
    assert only["ended_at"] is not None

    # An If-Match from before the removal is stale; a fresh save starts revision 2.
    r = await put(client, ws, parent["id"], [line(fabric)], revision=1)
    assert r.status_code == 412, r.text
    again = await save(client, ws, parent, [fabric])
    assert (again["revision"], again["status"]) == (2, "active")


# ---------------------------------------------------------------- AC3


@pytest.mark.parametrize(
    "rule",
    [
        "bom_self_component",
        "bom_cycle",
        "bom_duplicate_component",
        "bom_component_not_found",
        "bom_component_archived",
        "bom_unit_incompatible",
    ],
)
async def test_component_rules(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, rule: str
) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    good = line(fabric)
    details: dict[str, Any] = {}
    if rule == "bom_self_component":
        bad = line(parent)
    elif rule == "bom_cycle":
        # parent -> B -> C already; C may not take the parent.
        b, c = await rivet(client, ws), await rivet(client, ws)
        await save(client, ws, parent, [b])
        await save(client, ws, b, [c])
        r = await put(client, ws, c["id"], [good, line(parent)])
        assert r.status_code == 422, r.text
        assert r.json()["details"] == {
            "code": "bom_cycle",
            "line_no": 2,
            "sku": parent["sku"],
            "path": [parent["sku"], b["sku"], c["sku"]],
        }
        assert await stored(ws, c["id"]) == (0, 0)
        return
    elif rule == "bom_duplicate_component":
        bad = line(fabric, "1")
    elif rule == "bom_component_not_found":
        foreign = await product(client, other_ws, unit="MTR")
        bad = line(foreign)
        details = {"component_product_id": foreign["id"]}
    elif rule == "bom_component_archived":
        gone = await canvas(client, ws)
        r = await client.delete(f"{PRODUCTS}/{gone['id']}", headers={**ws.headers(), **match(1)})
        assert r.status_code == 204, r.text
        bad = line(gone)
        details = {"sku": gone["sku"]}
    else:
        bad = line(fabric, unit="C62")  # metres don't convert to pieces without a conversion
        good = line(await rivet(client, ws))
        details = {"sku": fabric["sku"], "unit": "C62", "component_unit": "MTR"}
    r = await put(client, ws, parent["id"], [good, bad])
    assert r.status_code == 422, r.text
    body = r.json()["details"]
    assert (body["code"], body["line_no"]) == (rule, 2)
    for key, value in details.items():
        assert body[key] == value
    assert "agent" not in r.json()["detail"].lower()
    assert await stored(ws, parent["id"]) == (0, 0)


async def test_deeper_cycle_and_its_path(client: httpx.AsyncClient, ws: Workspace) -> None:
    """A -> B -> C -> D: D may not take A (depth 3); replacing A's own BOM is not a cycle."""
    a, b, c, d = [await rivet(client, ws) for _ in range(4)]
    await save(client, ws, a, [b])
    await save(client, ws, b, [c])
    await save(client, ws, c, [d])
    r = await put(client, ws, d["id"], [line(a)])
    assert r.status_code == 422, r.text
    assert r.json()["details"]["path"] == [a["sku"], b["sku"], c["sku"], d["sku"]]
    # B -> A: a two-cycle through A's active BOM.
    r = await put(client, ws, b["id"], [line(a)], revision=1)
    assert r.status_code == 422, r.text
    assert r.json()["details"]["path"] == [a["sku"], b["sku"]]
    # A's BOM may swap B for D: A's own lines are the ones being replaced.
    swapped = await save(client, ws, a, [d], revision=1)
    assert swapped["revision"] == 2
    # Superseded revisions don't count: A -> D only now, so C may take A.
    assert (await save(client, ws, c, [a], revision=1))["revision"] == 2


async def test_crossing_saves_cannot_close_a_cycle(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """`PUT A {B}` and `PUT B {A}` at the same time (two requests, two transactions): the
    workspace lock runs them one after the other, so exactly one is saved and the other is
    refused with `bom_cycle`."""
    for _ in range(3):
        a, b = await rivet(client, ws), await rivet(client, ws)
        first, second = await asyncio.gather(
            put(client, ws, a["id"], [line(b)]), put(client, ws, b["id"], [line(a)])
        )
        assert sorted([first.status_code, second.status_code]) == [200, 422], (
            first.text,
            second.text,
        )
        refused = first if first.status_code == 422 else second
        assert code(refused) == "bom_cycle"
        assert sorted([await stored(ws, a["id"]), await stored(ws, b["id"])]) == [(0, 0), (1, 1)]


async def test_schema_limits(client: httpx.AsyncClient, ws: Workspace) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    for bad in (
        [line(fabric, scrap_pct="100")],
        [line(fabric, "0")],
        [line(fabric, "0.0000001")],
        [],
        [line(fabric)] * 201,
    ):
        r = await put(client, ws, parent["id"], bad)
        assert r.status_code == 422, r.text
    r = await client.put(
        bom_url(parent["id"]),
        json={"lines": [{**line(fabric), "quantity": 1.5}]},
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text
    assert await stored(ws, parent["id"]) == (0, 0)


# ---------------------------------------------------------------- AC4


async def test_archived_parent_is_read_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    made = await save(client, ws, parent, [fabric])
    # An archived component stays on the BOM, flagged.
    r = await client.delete(f"{PRODUCTS}/{fabric['id']}", headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text
    r = await client.delete(f"{PRODUCTS}/{parent['id']}", headers={**ws.headers(), **match(1)})
    assert r.status_code == 204, r.text

    got = await ok(await client.get(bom_url(parent["id"]), headers=ws.headers()))
    assert got["id"] == made["id"]
    assert got["lines"][0]["component_archived"] is True
    assert (
        len(
            (await ok(await client.get(bom_url(parent["id"], "/revisions"), headers=ws.headers())))[
                "items"
            ]
        )
        == 1
    )

    other = await canvas(client, ws)
    for r in (
        await put(client, ws, parent["id"], [line(other)], revision=1),
        await put(client, ws, parent["id"], [line(other)]),  # status before version
        await client.delete(bom_url(parent["id"]), headers={**ws.headers(), **match(1)}),
    ):
        assert r.status_code == 409, r.text
        assert code(r) == "product_archived"
    assert await stored(ws, parent["id"]) == (1, 1)


# ---------------------------------------------------------------- AC5


async def test_other_workspace_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    made = await save(client, ws, parent, [fabric])
    theirs = await product(client, other_ws, unit="MTR")
    h = {**other_ws.headers(), **match(1)}
    for r in (
        await client.get(bom_url(parent["id"]), headers=h),
        await client.get(bom_url(parent["id"], "/revisions"), headers=h),
        await client.put(bom_url(parent["id"]), json={"lines": [line(theirs)]}, headers=h),
        await client.delete(bom_url(parent["id"]), headers=h),
    ):
        assert r.status_code == 404, r.text
    # Unknown product id: 404 too.
    r = await client.get(bom_url(str(uuid.uuid4())), headers=ws.headers())
    assert r.status_code == 404, r.text
    assert code(r) != "bom_not_found"
    got = await ok(await client.get(bom_url(parent["id"]), headers=ws.headers()))
    assert (got["revision"], got["lines"]) == (1, made["lines"])
    assert await stored(ws, parent["id"]) == (1, 1)


# ---------------------------------------------------------------- AC6


async def test_viewer_reads_but_cannot_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    parent, fabric = await tote(client, ws), await canvas(client, ws)
    await save(client, ws, parent, [fabric])
    viewer = await ws.add_member(Role.VIEWER)
    assert (await ok(await client.get(bom_url(parent["id"]), headers=viewer)))["revision"] == 1
    await ok(await client.get(bom_url(parent["id"], "/revisions"), headers=viewer))
    h = {**viewer, **match(1)}
    r = await client.put(bom_url(parent["id"]), json={"lines": [line(fabric, "9")]}, headers=h)
    assert r.status_code == 403, r.text
    r = await client.delete(bom_url(parent["id"]), headers=h)
    assert r.status_code == 403, r.text
    assert await stored(ws, parent["id"]) == (1, 1)
