"""Row-level security for every tenant table of migration 0071: another workspace can't read,
change or delete them even with direct SQL as the app role, nor insert rows into this one; the
API answers 404 for another workspace's records."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    INSPECTIONS,
    PRODUCTS,
    inspection,
    match,
    ok,
    party,
    passing,
    product,
    spec,
    sys_ctx,
)

pytestmark = pytest.mark.asyncio

TABLES = (
    "product_specs",
    "product_spec_parameters",
    "product_certificates",
    "product_suppliers",
    "inspections",
    "inspection_results",
)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> dict[str, str]:
    """A row in every new table for `ws`."""
    p = await product(client, ws)
    s = await spec(client, ws, p["id"])
    cert = ok(
        await client.post(
            f"{PRODUCTS}/{p['id']}/certificates",
            json={"certificate_type": "gmp", "valid_to": "2027-12-31"},
            headers=ws.headers(),
        ),
        201,
    )
    supplier = await party(client, ws, ["supplier"])
    row = ok(
        await client.post(
            f"{PRODUCTS}/{p['id']}/suppliers",
            json={"supplier_id": supplier["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    insp = await inspection(client, ws, p["id"], results=passing(s))
    return {
        "product": p["id"],
        "spec": s["id"],
        "certificate": str(cert["id"]),
        "supplier": str(row["id"]),
        "inspection": str(insp["id"]),
    }


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_and_touches_only_its_rows(
    filled: dict[str, str], ws: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET created_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


async def test_cannot_write_a_row_for_another_tenant(
    filled: dict[str, str], ws: Workspace, other_ws: Workspace
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO product_certificates (id, tenant_id, product_id, certificate_type,"
                    " name, markets, version, created_at, updated_at)"
                    " VALUES (:id, :tenant, :product, 'halal', 'x', '{}', 1, now(), now())"
                ),
                {"id": uuid.uuid4(), "tenant": ws.tenant_id, "product": filled["product"]},
            )


async def test_the_api_hides_another_workspaces_records(
    client: httpx.AsyncClient, filled: dict[str, str], other_ws: Workspace
) -> None:
    h = other_ws.headers()
    p = filled["product"]
    for url in (
        f"{PRODUCTS}/{p}/specs",
        f"{PRODUCTS}/{p}/specs/{filled['spec']}",
        f"{PRODUCTS}/{p}/certificates",
        f"{PRODUCTS}/{p}/certificates/{filled['certificate']}",
        f"{PRODUCTS}/{p}/suppliers",
        f"{PRODUCTS}/{p}/suppliers/{filled['supplier']}",
        f"{INSPECTIONS}/{filled['inspection']}",
    ):
        assert (await client.get(url, headers=h)).status_code == 404, url
    r = await client.patch(
        f"{INSPECTIONS}/{filled['inspection']}", json={"notes": "x"}, headers={**h, **match(1)}
    )
    assert r.status_code == 404
    r = await client.post(
        INSPECTIONS, json={"product_id": p, "inspection_type": "incoming"}, headers=h
    )
    assert r.status_code == 404
    r = await client.get(f"{INSPECTIONS}?product_id={p}", headers=h)
    assert ok(r)["items"] == []
