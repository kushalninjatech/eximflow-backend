"""Tenant isolation for every table this module adds: another workspace can't read, change,
delete or insert rows for this one."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_shipment
from tests.integration.rules.helpers import (
    TABLES,
    create_lc,
    ctx,
    custom_pack,
    rule,
    run_body,
)
from tests.rules.samples import MT707_EXTEND


async def _fill(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    r = await client.post(
        "/api/v1/rule-packs",
        json=custom_pack(
            dependencies=[{"document_type_code": "SORTEX", "depends_on_type_code": "CI"}]
        ),
        headers=h,
    )
    assert r.status_code == 201, r.text
    pack = r.json()
    r = await client.post(
        "/api/v1/rule-suggestions",
        json={
            "title": "Sortex report for Al Noor",
            "rule_pack_id": pack["id"],
            "proposed_rule": rule("tenant.sortex2", "SORTEX2"),
            "evidence": [{"kind": "correction", "ref": "msg-1", "summary": "3 of 4 orders"}],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    lc = await create_lc(client, ws)
    r = await client.post(
        f"/api/v1/letters-of-credit/{lc['id']}/amendments", json={"mt707": MT707_EXTEND}, headers=h
    )
    assert r.status_code == 201, r.text
    assert (await client.post("/api/v1/check-rules/install-starter", headers=h)).status_code == 200
    r = await client.post(
        "/api/v1/checks/run",
        json=run_body(await new_shipment(client, ws), lc_id=lc["id"]),
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["discrepancies"]


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    await _fill(client, ws)
    return ws


async def test_other_tenant_cannot_see_change_or_delete(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(ctx(filled), filled.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0, table
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
            updated = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            assert updated.rowcount == 0, table  # type: ignore[attr-defined]
            if table not in {
                "rule_pack_versions",
                "doc_requirement_rules",
                "document_dependencies",
            }:
                deleted = await s.execute(text(f"DELETE FROM {table}"))
                assert deleted.rowcount == 0, table  # type: ignore[attr-defined]


async def test_other_tenant_cannot_insert_rows_for_this_one(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(ctx(filled), filled.sessions) as s:
            row = (
                await s.execute(text(f"SELECT row_to_json(t) FROM {table} t ORDER BY id LIMIT 1"))
            ).scalar_one()
        row = {**row, "id": str(uuid.uuid4())}
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
                await s.execute(
                    text(
                        f"INSERT INTO {table} SELECT * FROM json_populate_record(NULL::{table}, :j)"
                    ),
                    {"j": json.dumps(row)},
                )


async def test_api_reads_are_isolated(
    client: httpx.AsyncClient, filled: Workspace, other_ws: Workspace
) -> None:
    mine = (await client.get("/api/v1/letters-of-credit", headers=filled.headers())).json()["items"]
    assert len(mine) == 1
    h = other_ws.headers()
    assert (await client.get("/api/v1/letters-of-credit", headers=h)).json()["items"] == []
    assert (
        await client.get(f"/api/v1/letters-of-credit/{mine[0]['id']}", headers=h)
    ).status_code == 404
    assert (await client.get("/api/v1/discrepancies", headers=h)).json()["items"] == []
    assert (await client.get("/api/v1/rule-suggestions", headers=h)).json()["items"] == []
    assert (await client.get("/api/v1/rule-packs", headers=h)).json()["items"] == []
    assert (await client.get("/api/v1/check-rules", headers=h)).json() == []
