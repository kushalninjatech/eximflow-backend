"""lead sources: website and marketplace leads become enquiries

Revision ID: 0532
Revises: 0529
Create Date: 2026-12-05

Written by hand (ticket #316).

- New tenant table `lead_sources` (forced RLS): one channel with its public intake token (unique
  across workspaces), its HMAC secret (encrypted, `bytea`), auth mode, field map, default owner.
- `tenant_for_lead_source(text)`: a SECURITY DEFINER function owned by the scheduler role (it
  bypasses RLS), like `tenant_for_share_link`: it returns the tenant id of the source with that
  token whatever its state, NULL for an unknown token. The intake route then checks the state
  and the signature inside the tenant's own transaction.
- `requirements` gains `lead_source_id` (FK), `lead` (the lead block, jsonb) and
  `lead_duplicates`. Its `source_channel` CHECK gains `website` and `marketplace`.
- `imports.kind` gains `leads`; `notifications.kind` gains `lead_received`.

CHECKs are read from the catalog and extended, so this composes with other migrations that add
values in either order; the downgrade removes only what this adds (with the rows that use it).

The ticket reserved `down_revision = "0075"`; the branch's head when it was written was 0520, so
it chains there (one head; the orchestrator re-chains at merge).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0532"
down_revision: str | None = "0529"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "lead_sources"
SOURCES = ("website", "marketplace")
IMPORT_KIND = "leads"
NOTIFICATION_KIND = "lead_received"

LOOKUP_FUNCTION_SQL = """
CREATE FUNCTION tenant_for_lead_source(p_token text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM lead_sources WHERE token = p_token LIMIT 1
$$
"""
FUNCTION = ("tenant_for_lead_source", "text")


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> list[str]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


def _extend(table: str, column: str, *added: str) -> None:
    current = _live_values(table, column)
    _set(table, column, [*current, *(v for v in added if v not in current)])


def _shrink(table: str, column: str, *removed: str) -> None:
    _set(table, column, [v for v in _live_values(table, column) if v not in removed])


def _unforced(table: str, *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("marketplace", sa.String(length=32), nullable=True),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("auth_mode", sa.String(length=8), nullable=False),
        sa.Column("field_map", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("default_owner_id", sa.Uuid(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_lead_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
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
        sa.CheckConstraint(
            "kind IN ('website', 'marketplace', 'other')", name=op.f("ck_lead_sources_kind_valid")
        ),
        sa.CheckConstraint(
            "auth_mode IN ('hmac', 'token')", name=op.f("ck_lead_sources_auth_mode_valid")
        ),
        sa.ForeignKeyConstraint(
            ["default_owner_id"],
            ["users.id"],
            name=op.f("fk_lead_sources_default_owner_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lead_sources")),
        sa.UniqueConstraint("token", name=op.f("uq_lead_sources_token")),
    )
    op.create_index(op.f("ix_lead_sources_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index(
        "uq_lead_sources_tenant_name",
        TABLE,
        ["tenant_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)

    name, args = FUNCTION
    op.execute(LOOKUP_FUNCTION_SQL)
    op.execute(f"GRANT SELECT ON {TABLE} TO {SCHEDULER_ROLE}")
    # The scheduler role owns the function (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION {name}({args}) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO {APP_ROLE}")

    # ---------------------------------------------------------------- requirements
    op.add_column("requirements", sa.Column("lead_source_id", sa.Uuid(), nullable=True))
    op.add_column(
        "requirements",
        sa.Column("lead", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "requirements",
        sa.Column("lead_duplicates", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_requirements_lead_source_id_lead_sources"),
        "requirements",
        TABLE,
        ["lead_source_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_requirements_lead_source_id"), "requirements", ["lead_source_id"], unique=False
    )
    _extend("requirements", "source_channel", *SOURCES)
    _extend("imports", "kind", IMPORT_KIND)
    _extend("notifications", "kind", NOTIFICATION_KIND)


def downgrade() -> None:
    _unforced("notifications", f"DELETE FROM notifications WHERE kind = '{NOTIFICATION_KIND}'")
    _shrink("notifications", "kind", NOTIFICATION_KIND)
    # The rows of a leads import go with it (import rows cascade).
    _unforced("imports", f"DELETE FROM imports WHERE kind = '{IMPORT_KIND}'")
    _shrink("imports", "kind", IMPORT_KIND)
    # Enquiries that came from leads stay, as entered by hand.
    sources = ", ".join(f"'{s}'" for s in SOURCES)
    _unforced(
        "requirements",
        f"UPDATE requirements SET source_channel = 'manual' WHERE source_channel IN ({sources})",
    )
    _shrink("requirements", "source_channel", *SOURCES)
    op.drop_index(op.f("ix_requirements_lead_source_id"), table_name="requirements")
    op.drop_constraint(
        op.f("fk_requirements_lead_source_id_lead_sources"), "requirements", type_="foreignkey"
    )
    op.drop_column("requirements", "lead_duplicates")
    op.drop_column("requirements", "lead")
    op.drop_column("requirements", "lead_source_id")

    name, args = FUNCTION
    op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    op.execute(f"REVOKE ALL ON {TABLE} FROM {SCHEDULER_ROLE}")
    op.drop_index("uq_lead_sources_tenant_name", table_name=TABLE)
    op.drop_index(op.f("ix_lead_sources_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
