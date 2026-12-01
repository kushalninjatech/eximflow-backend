"""Tenant isolation for every table drafting and follow-ups add: another workspace can't read,
change, delete or insert rows for this one (CLAUDE.md rule 1)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from tests.integration.compose.support import TEMPLATES, generate, post
from tests.integration.compose.test_follow_ups import SI_AT, _world, fire, sys_ctx
from tests.integration.conftest import Workspace

TABLES = ("document_templates", "generated_documents", "follow_ups", "follow_up_steps")


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    await post(
        client,
        ws,
        TEMPLATES,
        {"document_type_code": "VGM", "name": "Ours", "source": "<p>{{ doc.number }}</p>"},
    )
    w = await _world(client, ws)
    await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    await fire(ws, SI_AT - timedelta(hours=48))
    return ws


async def test_other_tenant_cannot_see_change_or_delete(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(sys_ctx(filled), filled.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0, table
        async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
            updated = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            assert updated.rowcount == 0, table  # type: ignore[attr-defined]
            deleted = await s.execute(text(f"DELETE FROM {table}"))
            assert deleted.rowcount == 0, table  # type: ignore[attr-defined]


async def test_other_tenant_cannot_insert_rows_for_this_one(
    filled: Workspace, other_ws: Workspace
) -> None:
    for table in TABLES:
        async with tenant_session(sys_ctx(filled), filled.sessions) as s:
            row = (
                await s.execute(text(f"SELECT row_to_json(t) FROM {table} t ORDER BY id LIMIT 1"))
            ).scalar_one()
        row = {**row, "id": str(uuid.uuid4())}
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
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
