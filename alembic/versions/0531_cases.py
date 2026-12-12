"""cases: buyer and supplier complaints and requests tracked to resolution

Revision ID: 0531
Revises: 0358
Create Date: 2026-12-04

Written by hand.

`down_revision` is "0358" (FTA origin worksheets, the previous migration in its merge train),
not the "0075" the ticket reserved: that was the head when the ticket was written; this chains
onto the head of dev (one head, ADR 0006).

- New tenant tables (forced RLS): `cases` (entity-scoped, ADR 0130: the `set_entity_id` trigger
  fills the entity), `case_links` (the records a case is about) and `case_settings` (response
  targets per priority, one row per workspace).
- Record subjects gain `case` on comments, file links, interactions, outbound messages, message
  templates and desk cases. The CHECKs are read from the catalog and extended, so this composes
  with other migrations that add subjects in either order; the downgrade removes only this value.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's clean-up lifts it for
its statements inside this migration's transaction and puts it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0531"
down_revision: str | None = "0358"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("cases", "case_links", "case_settings")
NEW_SUBJECT = "case"
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages", "desk_cases")
NULLABLE_SUBJECT_TABLES = ("message_templates",)
OVERDUE_TIMER = "case.overdue"

CATEGORIES = ("documents", "quality", "delivery", "payment", "commercial", "other")
PRIORITIES = ("low", "normal", "high", "urgent")
SOURCES = ("manual", "inbox")
STATUSES = ("open", "waiting_on_party", "waiting_on_us", "resolved", "closed", "reopened")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(f"'{v}'" for v in values)})"


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _subjects(table: str) -> list[str]:
    """The values the table's subject CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": f"ck_{table}_subject_type_valid"},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_subjects(table: str, values: Sequence[str]) -> None:
    name = f"ck_{table}_subject_type_valid"
    expr = _in("subject_type", values)
    if table in NULLABLE_SUBJECT_TABLES:
        expr = f"subject_type IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def upgrade() -> None:
    op.create_table(
        "cases",
        sa.Column("ref", sa.String(length=32), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("priority", sa.String(length=8), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("message_thread_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(_in("category", CATEGORIES), name=op.f("ck_cases_category_valid")),
        sa.CheckConstraint(_in("priority", PRIORITIES), name=op.f("ck_cases_priority_valid")),
        sa.CheckConstraint(_in("source", SOURCES), name=op.f("ck_cases_source_valid")),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_cases_status_valid")),
        sa.CheckConstraint(
            "(source = 'inbox') = (message_thread_id IS NOT NULL)",
            name=op.f("ck_cases_inbox_has_thread"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_cases_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_cases_owner_id_users"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["message_thread_id"],
            ["message_threads.id"],
            name=op.f("fk_cases_message_thread_id_message_threads"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_cases_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cases")),
    )
    op.create_index(op.f("ix_cases_tenant_id"), "cases", ["tenant_id"])
    op.create_index(op.f("ix_cases_entity_id"), "cases", ["entity_id"])
    op.create_index(op.f("ix_cases_party_id"), "cases", ["party_id"])
    op.create_index(op.f("ix_cases_message_thread_id"), "cases", ["message_thread_id"])
    op.create_index("uq_cases_tenant_ref", "cases", ["tenant_id", "ref"], unique=True)
    op.create_index(
        "uq_cases_message_thread",
        "cases",
        ["message_thread_id"],
        unique=True,
        postgresql_where=sa.text("message_thread_id IS NOT NULL"),
    )
    op.create_index("ix_cases_status", "cases", ["tenant_id", "status", "created_at"])
    op.create_index("ix_cases_created", "cases", ["tenant_id", "created_at", "id"])
    op.create_index("ix_cases_owner", "cases", ["tenant_id", "owner_id"])
    op.create_index("ix_cases_due", "cases", ["tenant_id", "due_at"])
    # A root record: a missing entity comes from the caller's chosen entity, else the workspace
    # default (ADR 0130 §2).
    op.execute(
        "CREATE TRIGGER trg_cases_entity BEFORE INSERT ON cases "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id()"
    )

    op.create_table(
        "case_links",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_links_case_id_cases"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_links")),
        sa.UniqueConstraint(
            "case_id", "subject_type", "subject_id", name=op.f("uq_case_links_target")
        ),
    )
    op.create_index(op.f("ix_case_links_tenant_id"), "case_links", ["tenant_id"])
    op.create_index("ix_case_links_case", "case_links", ["tenant_id", "case_id"])

    op.create_table(
        "case_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("response_hours", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_case_settings")),
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        if NEW_SUBJECT not in current:
            _set_subjects(table, [*current, NEW_SUBJECT])


def downgrade() -> None:
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type = '{NEW_SUBJECT}'")
        _set_subjects(table, [s for s in _subjects(table) if s != NEW_SUBJECT])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type = '{NEW_SUBJECT}'")
    _unforced("timers", f"DELETE FROM timers WHERE kind = '{OVERDUE_TIMER}'")

    op.drop_table("case_settings")
    op.drop_index("ix_case_links_case", table_name="case_links")
    op.drop_index(op.f("ix_case_links_tenant_id"), table_name="case_links")
    op.drop_table("case_links")

    op.execute("DROP TRIGGER trg_cases_entity ON cases")
    for name in ("ix_cases_due", "ix_cases_owner", "ix_cases_created", "ix_cases_status"):
        op.drop_index(name, table_name="cases")
    op.drop_index("uq_cases_message_thread", table_name="cases")
    op.drop_index("uq_cases_tenant_ref", table_name="cases")
    for column in ("message_thread_id", "party_id", "entity_id", "tenant_id"):
        op.drop_index(op.f(f"ix_cases_{column}"), table_name="cases")
    op.drop_table("cases")
