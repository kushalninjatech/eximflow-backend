"""intake: message analyses (Inbox cards), commitments, requirement analyses; two new risk flags

Revision ID: 0023
Revises: 0015
Create Date: 2026-12-01

ADR 0049-0051. The intake workflow adds the `prompt_injection` and `suspected_phishing` risk flags,
so the CHECK constraints on `message_threads.risk_flags` and `messages.risk_flags` (a partitioned
parent: the constraint propagates to every partition) are widened; downgrade narrows them again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0023"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("message_analyses", "commitments", "requirement_analyses")

OLD_FLAGS = ("lookalike_domain", "bank_detail_change", "urgency_pressure", "risky_attachment")
NEW_FLAGS = (*OLD_FLAGS, "prompt_injection", "suspected_phishing")
INTENTS = (
    "rfq",
    "purchase_order",
    "booking_confirmation",
    "bl_draft",
    "certificate",
    "payment_advice",
    "query",
    "commitment",
    "complaint",
    "other",
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _flags_check(column: str, flags: Sequence[str]) -> str:
    return f"{column} <@ ARRAY[{_in(flags)}]::varchar[]"


def _timestamps() -> list[sa.Column[object]]:
    return [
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
    ]


def _replace_flag_checks(flags: Sequence[str]) -> None:
    for table in ("message_threads", "messages"):
        name = f"ck_{table}_risk_flags_valid"
        # op.f(): the name is final; the naming convention must not prefix it again.
        op.drop_constraint(op.f(name), table, type_="check")
        op.create_check_constraint(op.f(name), table, _flags_check("risk_flags", flags))


def upgrade() -> None:
    _replace_flag_checks(NEW_FLAGS)

    op.create_table(
        "message_analyses",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("translated", sa.Boolean(), nullable=False),
        sa.Column("translation_key", sa.String(length=300), nullable=True),
        sa.Column("intent", sa.String(length=32), nullable=True),
        sa.Column("secondary_intents", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=True),
        sa.Column("facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("urgency", sa.String(length=16), nullable=True),
        sa.Column("risk_flags", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("risk_details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("link_decision", sa.String(length=24), nullable=True),
        sa.Column("link_candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("linked_target_type", sa.String(length=16), nullable=True),
        sa.Column("linked_target_id", sa.Uuid(), nullable=True),
        sa.Column("suggested_actions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("attachments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("commitment_id", sa.Uuid(), nullable=True),
        sa.Column("requirement_id", sa.Uuid(), nullable=True),
        sa.Column("ai_runs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=16), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('completed', 'needs_review', 'deferred', 'held')",
            name=op.f("ck_message_analyses_status_valid"),
        ),
        sa.CheckConstraint(
            f"intent IS NULL OR intent IN ({_in(INTENTS)})",
            name=op.f("ck_message_analyses_intent_valid"),
        ),
        sa.CheckConstraint(
            "link_decision IS NULL OR link_decision IN "
            "('auto_linked', 'needs_linking', 'already_linked', 'not_linked_held')",
            name=op.f("ck_message_analyses_link_decision_valid"),
        ),
        sa.CheckConstraint(
            "linked_target_type IS NULL OR linked_target_type IN ('shipment', 'sales_order')",
            name=op.f("ck_message_analyses_linked_target_type_valid"),
        ),
        sa.CheckConstraint(
            _flags_check("risk_flags", NEW_FLAGS),
            name=op.f("ck_message_analyses_risk_flags_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["message_threads.id"],
            name=op.f("fk_message_analyses_thread_id_message_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_analyses")),
        sa.UniqueConstraint("tenant_id", "message_id", name="uq_message_analyses_message"),
    )
    op.create_index(
        "ix_message_analyses_thread", "message_analyses", ["thread_id", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_message_analyses_tenant_id"), "message_analyses", ["tenant_id"], unique=False
    )

    op.create_table(
        "commitments",
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        sa.Column("promise", sa.String(length=200), nullable=False),
        sa.Column("due_text", sa.String(length=100), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_source", sa.String(length=16), nullable=False),
        sa.Column("involves_document", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("evidence", sa.String(length=300), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=16), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_message_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('open', 'fulfilled', 'follow_up_proposed', 'overdue', 'cancelled')",
            name=op.f("ck_commitments_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["message_threads.id"],
            name=op.f("fk_commitments_thread_id_message_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_commitments")),
        sa.UniqueConstraint("tenant_id", "message_id", name="uq_commitments_message"),
    )
    op.create_index(
        "ix_commitments_thread_status",
        "commitments",
        ["tenant_id", "thread_id", "status"],
        unique=False,
    )
    op.create_index(op.f("ix_commitments_tenant_id"), "commitments", ["tenant_id"], unique=False)

    op.create_table(
        "requirement_analyses",
        sa.Column("requirement_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("runs", sa.Integer(), nullable=False),
        sa.Column("analysed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("gaps", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("product_matches", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("required_documents", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("compliance_notes", postgresql.ARRAY(sa.String(length=300)), nullable=False),
        sa.Column("credit", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("term_deviations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("clarifying_question", sa.String(length=2000), nullable=True),
        sa.Column("clarifying_approval_id", sa.Uuid(), nullable=True),
        sa.Column("quotation_id", sa.Uuid(), nullable=True),
        sa.Column("quotation_approval_id", sa.Uuid(), nullable=True),
        sa.Column("notes", postgresql.ARRAY(sa.String(length=300)), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=16), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('completed', 'needs_review', 'deferred')",
            name=op.f("ck_requirement_analyses_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_requirement_analyses_requirement_id_requirements"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirement_analyses")),
        sa.UniqueConstraint(
            "tenant_id", "requirement_id", name="uq_requirement_analyses_requirement"
        ),
    )
    op.create_index(
        op.f("ix_requirement_analyses_tenant_id"),
        "requirement_analyses",
        ["tenant_id"],
        unique=False,
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)
    # Rows of every tenant must be narrowed, and the owner is subject to FORCE'd RLS too:
    # lift the force for the duration of this migration transaction only.
    for table in ("message_threads", "messages"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "UPDATE message_threads SET risk_flags = ARRAY(SELECT unnest(risk_flags) "
        f"INTERSECT SELECT unnest(ARRAY[{_in(OLD_FLAGS)}]::varchar[]))::varchar[] "
        f"WHERE NOT risk_flags <@ ARRAY[{_in(OLD_FLAGS)}]::varchar[]"
    )
    op.execute(
        "UPDATE messages SET risk_flags = ARRAY(SELECT unnest(risk_flags) "
        f"INTERSECT SELECT unnest(ARRAY[{_in(OLD_FLAGS)}]::varchar[]))::varchar[] "
        f"WHERE NOT risk_flags <@ ARRAY[{_in(OLD_FLAGS)}]::varchar[]"
    )
    # Threads stay held; only the reason the old code can't name is cleared.
    op.execute(
        "UPDATE message_threads SET hold_reason = NULL "
        "WHERE hold_reason IN ('prompt_injection', 'suspected_phishing')"
    )
    for table in ("message_threads", "messages"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    _replace_flag_checks(OLD_FLAGS)
