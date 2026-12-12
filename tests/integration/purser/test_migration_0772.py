"""Migration 0772 (#632): `quotations.source_approval_id` (FK `approvals` ON DELETE SET NULL) with a
partial unique index per tenant, and a clean downgrade that keeps the quotations (on a database of
its own)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.approvals.conftest import make_recipient, proposal, propose
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.orders_support import create_quotation, line, party, product

ROOT = Path(__file__).resolve().parents[3]
INDEX = "uq_quotations_source_approval"
FK = "fk_quotations_source_approval_id_approvals"


def _system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _schema(engine: AsyncEngine) -> tuple[bool, bool, bool]:
    async with engine.connect() as conn:
        column = await conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns"
                " WHERE table_name = 'quotations' AND column_name = 'source_approval_id'"
            )
        )
        index = await conn.scalar(
            text("SELECT count(*) FROM pg_indexes WHERE indexname = :i"), {"i": INDEX}
        )
        fk = await conn.scalar(
            text("SELECT count(*) FROM pg_constraint WHERE conname = :c AND contype = 'f'"),
            {"c": FK},
        )
    return column == 1, index == 1, fk == 1


async def _quotation(client: httpx.AsyncClient, ws: Workspace) -> uuid.UUID:
    tag = uuid.uuid4().hex[:6]
    customer = await party(client, ws, f"Rheinfeld Chemie Synthetic {tag}", ["customer"])
    prod = await product(client, ws, f"ACE-{tag}", "Acetone (synthetic)")
    return uuid.UUID((await create_quotation(client, ws, customer, [line(prod)]))["id"])


async def _link(ws: Workspace, quotation_id: uuid.UUID, approval_id: uuid.UUID) -> None:
    async with tenant_session(_system(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE quotations SET source_approval_id = :a WHERE id = :q"),
            {"a": approval_id, "q": quotation_id},
        )


async def test_ac8_round_trip_and_unique(
    private_client: httpx.AsyncClient, private_stack: PrivateStack, private_ws: Workspace
) -> None:
    client, ws, engine = private_client, private_ws, private_stack.owner_engine
    assert await _schema(engine) == (True, True, True)

    rec = await make_recipient(ws)
    approval = (await propose(ws, proposal(rec))).approval.id
    linked = await _quotation(client, ws)
    second = await _quotation(client, ws)
    await _link(ws, linked, approval)

    # One quotation per approval in a tenant.
    with pytest.raises(IntegrityError) as twice:
        await _link(ws, second, approval)
    assert INDEX in str(twice.value)

    async with tenant_session(_system(ws), ws.sessions) as s:
        before = (await s.execute(text("SELECT count(*) FROM quotations"))).scalar_one()

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    try:
        # The revision 0772 sits on (re-chained at each train), not a literal id.
        script = ScriptDirectory.from_config(cfg).get_revision("0772")
        assert script is not None
        below = script.down_revision
        assert isinstance(below, str)
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert await _schema(engine) == (False, False, False)
        async with tenant_session(_system(ws), ws.sessions) as s:
            kept = await s.execute(
                text("SELECT count(*) FROM quotations WHERE id IN (:a, :b)"),
                {"a": linked, "b": second},
            )
            assert kept.scalar_one() == 2
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _schema(engine) == (True, True, True)
    async with tenant_session(_system(ws), ws.sessions) as s:
        after = (await s.execute(text("SELECT count(*) FROM quotations"))).scalar_one()
        link = await s.execute(
            text("SELECT source_approval_id FROM quotations WHERE id = :q"), {"q": linked}
        )
        assert link.scalar_one() is None  # the link is dropped on downgrade, the row kept
    assert after == before

    # One head.
    assert len(ScriptDirectory.from_config(cfg).get_heads()) == 1
