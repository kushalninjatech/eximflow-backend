"""Tenant isolation for every Purser / memory / skill table, the migration's fidelity to the models,
and the approvals constraints that keep confirm_memory / adopt_rule out of autonomy policies."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.base import Base
from app.db.session import tenant_session
from app.models.memory import MemoryItem
from app.models.purser import PurserConversation, PurserMessage
from app.models.skill import Skill, SkillVersion
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import current_user, system_ctx

TABLES = ("purser_conversations", "purser_messages", "memory_items", "skills", "skill_versions")


async def seed(ws: Workspace) -> dict[str, uuid.UUID]:
    owner = await current_user(ws)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        conv = PurserConversation(
            tenant_id=ws.tenant_id, user_id=owner.user_id, status="active", message_count=0
        )
        skill = Skill(tenant_id=ws.tenant_id, name=f"s-{uuid.uuid4().hex[:6]}", description="d")
        s.add_all([conv, skill])
        await s.flush()
        msg = PurserMessage(
            tenant_id=ws.tenant_id,
            conversation_id=conv.id,
            seq=1,
            role="user",
            content="hi",
            status="complete",
            tool_calls=[],
            citations=[],
            rejected_citations=[],
            ai_run_ids=[],
            approval_ids=[],
            memory_ids=[],
        )
        version = SkillVersion(
            tenant_id=ws.tenant_id,
            skill_id=skill.id,
            version_no=1,
            prompt_template="Do it well.",
            tool_allowlist=["list_cutoffs"],
            examples=[],
            eval_suite_id="purser.core.v1",
            content_hash="0" * 64,
            status="draft",
            eval_status="not_run",
        )
        memory = MemoryItem(
            tenant_id=ws.tenant_id,
            scope="tenant",
            kind="fact",
            text="A fact",
            status="proposed",
            source="manual",
            provenance=[],
            confidence=0.5,
            conflicts_with_ids=[],
        )
        s.add_all([msg, version, memory])
        await s.flush()
        return {
            "purser_conversations": conv.id,
            "purser_messages": msg.id,
            "memory_items": memory.id,
            "skills": skill.id,
            "skill_versions": version.id,
        }


MODELS: dict[str, Any] = {
    "purser_conversations": PurserConversation,
    "purser_messages": PurserMessage,
    "memory_items": MemoryItem,
    "skills": Skill,
    "skill_versions": SkillVersion,
}


async def test_tenant_a_cannot_read_or_write_tenant_b(ws: Workspace, other_ws: Workspace) -> None:
    mine, theirs = await seed(ws), await seed(other_ws)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        for table, model in MODELS.items():
            ids = set((await s.execute(select(model.id))).scalars())
            assert mine[table] in ids, table
            assert theirs[table] not in ids, table
            changed = await s.execute(
                text(f"UPDATE {table} SET tenant_id = tenant_id WHERE id = :id"),
                {"id": theirs[table]},
            )
            assert changed.rowcount == 0, table


@pytest.mark.parametrize("table", TABLES)
async def test_a_row_cannot_be_moved_to_another_tenant(
    ws: Workspace, other_ws: Workspace, table: str
) -> None:
    mine = await seed(ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(system_ctx(ws), ws.sessions) as s:
            await s.execute(
                text(f"UPDATE {table} SET tenant_id = :t WHERE id = :id"),
                {"t": other_ws.tenant_id, "id": mine[table]},
            )


async def test_active_skill_version_must_have_passed_evals(ws: Workspace) -> None:
    ids = await seed(ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(system_ctx(ws), ws.sessions) as s:
            await s.execute(
                text("UPDATE skill_versions SET status = 'active' WHERE id = :id"),
                {"id": ids["skill_versions"]},
            )


async def test_no_policy_can_make_learned_facts_automatic(ws: Workspace) -> None:
    for action in ("confirm_memory", "adopt_rule"):
        with pytest.raises(DBAPIError):
            async with tenant_session(system_ctx(ws), ws.sessions) as s:
                await s.execute(
                    text(
                        "INSERT INTO autonomy_policies (id, tenant_id, automation, action_type, "
                        "recipient_class, level, conditions, consecutive_approved_as_is, "
                        "approved_as_is_total, edited_total, rejected_total, version) VALUES "
                        "(:id, :t, 'purser', :a, 'other', 'act_then_tell', '{}', 0, 0, 0, 0, 1)"
                    ),
                    {"id": uuid.uuid4(), "t": ws.tenant_id, "a": action},
                )


def _diff(conn: Connection) -> list[Any]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})

    def touches(diff: Any) -> bool:
        items = diff if isinstance(diff, list) else [diff]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                if isinstance(part, str) and part in TABLES:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in TABLES or table in TABLES:
                    return True
        return False

    return [d for d in compare_metadata(ctx, Base.metadata) if touches(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
