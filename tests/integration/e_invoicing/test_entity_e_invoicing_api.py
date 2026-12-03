"""E-invoicing scope of a legal entity (#57): the pack's schemes merged with the tenant's answers,
If-Match, audit and event, the `in_scope` helper, tenant isolation and permissions."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import httpx
from sqlalchemy import text

from app.api.deps import get_e_invoicing_service  # noqa: F401 - the route's dependency
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository
from app.repositories.entity import LegalEntityRepository
from app.services.e_invoicing_service import EInvoicingService
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.masters.support import (
    ENTITIES,
    default_entity,
    member_headers,
    ok,
    problem,
    with_etag,
)

BODY = {"in_scope": True, "since": "2023-08-01", "basis": "Aggregate turnover above 5 crore"}


def url(entity_id: str, scheme: str = "IRN") -> str:
    return (
        f"{ENTITIES}/{entity_id}/e-invoicing/{scheme}"
        if scheme
        else f"{ENTITIES}/{entity_id}/e-invoicing"
    )


async def _rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def test_ac1_in_entity_lists_irn_with_phases_and_no_answer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    items = (await ok(await client.get(url(entity["id"], ""), headers=ws.headers())))["items"]
    irn = next(i for i in items if i["scheme_code"] == "IRN")
    assert irn["scheme_name"] == "GST e-invoice (IRN)"
    assert irn["issued_through"]
    assert irn["status"] in {"verified", "to_verify"}
    assert irn["phases"]
    assert {"starts", "scope", "threshold", "currency"} <= set(irn["phases"][0])
    assert irn["in_scope"] is None
    assert (irn["since"], irn["basis"], irn["version"]) == (None, None, None)


async def test_ac2_put_stores_audits_and_needs_if_match_to_change(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    first = await client.put(url(entity["id"]), json=BODY, headers=ws.headers())
    stored = await ok(first)
    assert (stored["in_scope"], stored["since"], stored["version"]) == (True, "2023-08-01", 1)
    assert stored["basis"] == BODY["basis"]
    assert first.headers["ETag"] == 'W/"1"'
    listed = (await ok(await client.get(url(entity["id"], ""), headers=ws.headers())))["items"]
    assert next(i for i in listed if i["scheme_code"] == "IRN")["in_scope"] is True

    events = await _rows(
        ws, "SELECT payload FROM domain_events WHERE type = 'entity.e_invoicing_changed'"
    )
    assert len(events) == 1
    assert events[0][0]["scheme_code"] == "IRN"
    audit = await _rows(
        ws, "SELECT changes FROM audit_log WHERE subject_id = :id", id=uuid.UUID(entity["id"])
    )
    assert any("in_scope" in (r[0] or {}) for r in audit)

    problem(await client.put(url(entity["id"]), json=BODY, headers=ws.headers()), 428)
    stale = with_etag(ws.headers(), 7)
    problem(
        await client.put(url(entity["id"]), json={**BODY, "in_scope": False}, headers=stale), 412
    )
    second = await client.put(
        url(entity["id"]), json={**BODY, "in_scope": False}, headers=with_etag(ws.headers(), 1)
    )
    changed = await ok(second)
    assert (changed["in_scope"], changed["version"]) == (False, 2)
    assert second.headers["ETag"] == 'W/"2"'
    # An identical write changes nothing: same version, no new event.
    same = await ok(
        await client.put(
            url(entity["id"]), json={**BODY, "in_scope": False}, headers=with_etag(ws.headers(), 2)
        )
    )
    assert same["version"] == 2
    events = await _rows(
        ws, "SELECT 1 FROM domain_events WHERE type = 'entity.e_invoicing_changed'"
    )
    assert len(events) == 2


async def test_ac3_in_scope_helper_is_false_before_since_true_after_and_false_without_row(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    eid = uuid.UUID(entity["id"])
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)

    async def check(on: date) -> bool:
        async with tenant_session(ctx, ws.sessions) as s:
            service = EInvoicingService(
                ctx,
                entities=LegalEntityRepository(s),
                scopes=EntityEInvoiceScopeRepository(s),
                audit=AuditRepository(s),
                events=EventRepository(s),
            )
            return await service.in_scope(eid, "IRN", on)

    assert await check(date(2024, 1, 1)) is False
    await ok(await client.put(url(entity["id"]), json=BODY, headers=ws.headers()))
    assert await check(date(2023, 7, 31)) is False
    assert await check(date(2023, 8, 1)) is True
    assert await check(date(2026, 1, 1)) is True
    await ok(
        await client.put(
            url(entity["id"]), json={**BODY, "in_scope": False}, headers=with_etag(ws.headers(), 1)
        )
    )
    assert await check(date(2026, 1, 1)) is False


async def test_ac4_unknown_scheme_is_422_and_pack_without_schemes_lists_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    problem(
        await client.put(url(entity["id"], "NOPE"), json=BODY, headers=ws.headers()),
        422,
        "e_invoice_scheme_unknown",
    )
    created = await ok(
        await client.post(
            ENTITIES,
            json={
                "code": "NOZ",
                "legal_name": "Synthetic Trading Ltd",
                "country": "NZ",
                "base_currency": "NZD",
                "timezone": "Pacific/Auckland",
            },
            headers=ws.headers(),
        ),
        201,
    )
    listed = await ok(await client.get(url(created["id"], ""), headers=ws.headers()))
    assert listed == {"items": []}
    problem(
        await client.put(url(created["id"]), json=BODY, headers=ws.headers()),
        422,
        "e_invoice_scheme_unknown",
    )


async def test_ac5_other_tenants_entity_is_404_and_viewer_reads_but_cannot_write(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await default_entity(client, other_ws)
    problem(await client.get(url(theirs["id"], ""), headers=ws.headers()), 404)
    problem(await client.put(url(theirs["id"]), json=BODY, headers=ws.headers()), 404)

    mine = await default_entity(client, ws)
    viewer, _ = await member_headers(client, ws, Role.VIEWER)
    await ok(await client.get(url(mine["id"], ""), headers=viewer))
    denied = await client.put(url(mine["id"]), json=BODY, headers=viewer)
    assert denied.status_code == 403, denied.text


async def test_second_workspace_answers_are_separate(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, ws: Workspace
) -> None:
    mine = await default_entity(client, ws)
    await ok(await client.put(url(mine["id"]), json=BODY, headers=ws.headers()))
    other = await make_workspace()
    theirs = await default_entity(client, other)
    listed = (await ok(await client.get(url(theirs["id"], ""), headers=other.headers())))["items"]
    assert next(i for i in listed if i["scheme_code"] == "IRN")["in_scope"] is None


async def test_validation_rejects_unknown_fields_and_long_basis(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    for body in ({**BODY, "extra": 1}, {**BODY, "basis": "x" * 301}, {"since": "2023-08-01"}):
        r = await client.put(url(entity["id"]), json=body, headers=ws.headers())
        assert r.status_code == 422, r.text


async def test_yes_without_since_is_422_and_blank_basis_clears_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    problem(
        await client.put(url(entity["id"]), json={"in_scope": True}, headers=ws.headers()),
        422,
        "e_invoice_since_required",
    )
    await ok(await client.put(url(entity["id"]), json=BODY, headers=ws.headers()))
    cleared = await ok(
        await client.put(
            url(entity["id"]), json={**BODY, "basis": "  "}, headers=with_etag(ws.headers(), 1)
        )
    )
    assert (cleared["basis"], cleared["version"]) == (None, 2)


async def test_audit_is_one_precise_row_per_change_and_none_for_an_identical_write(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entity = await default_entity(client, ws)
    eid = uuid.UUID(entity["id"])

    async def audit_rows() -> list[Any]:
        rows = await _rows(
            ws, "SELECT subject_type, changes FROM audit_log WHERE subject_id = :id", id=eid
        )
        return [r for r in rows if "in_scope" in (r[1] or {})]

    await ok(await client.put(url(entity["id"]), json=BODY, headers=ws.headers()))
    rows = await audit_rows()
    assert len(rows) == 1
    assert rows[0][0] == "legal_entity"
    assert rows[0][1]["in_scope"]["to"] is True
    await ok(await client.put(url(entity["id"]), json=BODY, headers=with_etag(ws.headers(), 1)))
    assert len(await audit_rows()) == 1
    await ok(
        await client.put(
            url(entity["id"]), json={**BODY, "in_scope": False}, headers=with_etag(ws.headers(), 1)
        )
    )
    rows = await audit_rows()
    assert len(rows) == 2
    assert any(
        r[1]["in_scope"].get("from") is True and r[1]["in_scope"]["to"] is False for r in rows
    )


async def test_archived_entity_is_409_before_the_version_check(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    default = await default_entity(client, ws)
    spare = await ok(
        await client.post(
            ENTITIES,
            json={
                "code": "SPARE",
                "legal_name": "Spare Trading Pvt Ltd",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert spare["id"] != default["id"]
    await ok(await client.put(url(spare["id"]), json=BODY, headers=ws.headers()))
    gone = await client.delete(
        f"{ENTITIES}/{spare['id']}", headers=with_etag(ws.headers(), spare["version"])
    )
    assert gone.status_code == 204, gone.text
    problem(
        await client.put(url(spare["id"]), json=BODY, headers=ws.headers()), 409, "subject_archived"
    )
    problem(
        await client.put(url(spare["id"]), json=BODY, headers=with_etag(ws.headers(), 99)),
        409,
        "subject_archived",
    )
