"""Tenant isolation for every table C3 adds (`message_templates`, `outbound_messages`,
`document_data_overrides`): another workspace can't read, change, delete or insert rows for this
one, and without a tenant nothing is visible (CLAUDE.md rule 1)."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace
from tests.integration.messages.support import API, buyer, ok, shipment, system

TABLES = ("message_templates", "outbound_messages", "document_data_overrides")


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    await ok(
        await client.post(
            f"{API}/message-templates",
            json={"name": "Cover", "body_template": "Hello {{ contact.name }}"},
            headers=ws.headers(),
        ),
        201,
    )
    b = await buyer(client, ws)
    s = await shipment(client, ws, b.party)
    await ok(
        await client.post(
            f"{API}/messages",
            json={
                "subject_type": "shipment",
                "subject_id": s["id"],
                "channel": "email",
                "party_id": b.party,
                "contact_ids": [b.email_contact],
                "body": "Hello",
                "confirm_first_contact": True,
            },
            headers=ws.headers(),
        ),
        201,
    )
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.put(
        f"{API}/documents/{gen['document_id']}/data",
        json={"overrides": {"master.lines.0.marks": "X"}},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    return ws


async def test_other_tenant_cannot_see_change_or_delete(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(system(filled), filled.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0, table
        async with tenant_session(system(other_ws), other_ws.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
            updated = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            assert updated.rowcount == 0, table  # type: ignore[attr-defined]
            deleted = await s.execute(text(f"DELETE FROM {table}"))
            assert deleted.rowcount == 0, table  # type: ignore[attr-defined]


async def test_other_tenant_cannot_insert_rows_for_this_one(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(system(filled), filled.sessions) as s:
            row = (
                await s.execute(text(f"SELECT row_to_json(t) FROM {table} t ORDER BY id LIMIT 1"))
            ).scalar_one()
        row = {**row, "id": str(uuid.uuid4())}
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(system(other_ws), other_ws.sessions) as s:
                await s.execute(
                    text(
                        f"INSERT INTO {table} SELECT * FROM json_populate_record(NULL::{table}, :j)"
                    ),
                    {"j": json.dumps(row)},
                )


async def test_without_a_tenant_nothing_is_visible(filled: Workspace) -> None:
    async with filled.sessions() as s:
        for table in TABLES:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
