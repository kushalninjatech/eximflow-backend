"""purser + memory: conversations, messages, memory items, skills (tenant RLS); new approval actions

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-01

ADR 0058-0062. Besides the five tenant tables, the approvals CHECK constraints learn two internal,
never-automatic action types: `confirm_memory` and `adopt_rule` (a person confirms what the AI
learned before it is used, BUILD_PROMPT §11.2).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = (
    "purser_conversations",
    "purser_messages",
    "memory_items",
    "skills",
    "skill_versions",
)

_ACTIONS_OLD = (
    "'send_message', 'send_reminder', 'send_document', 'send_buyer_update', 'request_amendment', "
    "'send_payment_reminder', 'submit_shipping_instructions', 'finalize_document', "
    "'select_freight_quote', 'move_money', 'change_bank_details', 'government_filing', "
    "'accept_lc_amendment', 'change_buyer_commitment', 'delete_data'"
)
_ACTIONS_NEW = _ACTIONS_OLD + ", 'confirm_memory', 'adopt_rule'"
_NEVER_OLD = (
    "'accept_lc_amendment', 'change_bank_details', 'change_buyer_commitment', 'delete_data', "
    "'government_filing', 'move_money'"
)
_NEVER_NEW = (
    "'accept_lc_amendment', 'adopt_rule', 'change_bank_details', 'change_buyer_commitment', "
    "'confirm_memory', 'delete_data', 'government_filing', 'move_money'"
)


def _approval_checks(actions: str, never: str) -> None:
    for name in (
        "ck_approvals_action_type_valid",
        "ck_approvals_auto_only_when_allowed",
    ):
        op.execute(f"ALTER TABLE approvals DROP CONSTRAINT IF EXISTS {name}")
    for name in (
        "ck_autonomy_policies_action_type_valid",
        "ck_autonomy_policies_never_automatic",
    ):
        op.execute(f"ALTER TABLE autonomy_policies DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        "ALTER TABLE approvals ADD CONSTRAINT ck_approvals_action_type_valid "
        f"CHECK (action_type IN ({actions}))"
    )
    op.execute(
        "ALTER TABLE approvals ADD CONSTRAINT ck_approvals_auto_only_when_allowed CHECK ("
        f"autonomy_policy_id IS NULL OR (action_type NOT IN ({never}) AND "
        "(recipient_class IS NULL OR recipient_class NOT IN ('government', 'new_recipient')) "
        "AND NOT first_contact))"
    )
    op.execute(
        "ALTER TABLE autonomy_policies ADD CONSTRAINT ck_autonomy_policies_action_type_valid "
        f"CHECK (action_type IN ({actions}))"
    )
    op.execute(
        "ALTER TABLE autonomy_policies ADD CONSTRAINT ck_autonomy_policies_never_automatic "
        f"CHECK (level = 'always_ask' OR (action_type NOT IN ({never}) "
        "AND recipient_class NOT IN ('government', 'new_recipient')))"
    )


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


def _audit() -> list[sa.Column[object]]:
    return [
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def upgrade() -> None:
    _approval_checks(_ACTIONS_NEW, _NEVER_NEW)

    op.create_table(
        "purser_conversations",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("skill_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('active', 'archived')", name=op.f("ck_purser_conversations_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_purser_conversations_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purser_conversations")),
    )
    op.create_index(
        "ix_purser_conversations_user",
        "purser_conversations",
        ["tenant_id", "user_id", "last_message_at"],
    )
    op.create_index(
        op.f("ix_purser_conversations_tenant_id"), "purser_conversations", ["tenant_id"]
    )

    op.create_table(
        "purser_messages",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("stop_reason", sa.String(length=32), nullable=True),
        sa.Column("tool_calls", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rejected_citations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("read_untrusted", sa.Boolean(), nullable=False),
        sa.Column("ai_run_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("approval_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("memory_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("skill_version_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "role IN ('user', 'assistant')", name=op.f("ck_purser_messages_role_valid")
        ),
        sa.CheckConstraint(
            "status IN ('complete', 'stopped', 'failed')",
            name=op.f("ck_purser_messages_status_valid"),
        ),
        sa.CheckConstraint(
            "stop_reason IS NULL OR stop_reason IN ('step_limit', 'turn_budget', "
            "'tenant_budget', 'rate_limited', 'providers_unavailable', 'no_answer')",
            name=op.f("ck_purser_messages_stop_reason_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["purser_conversations.id"],
            name=op.f("fk_purser_messages_conversation_id_purser_conversations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purser_messages")),
        sa.UniqueConstraint(
            "conversation_id", "seq", name=op.f("uq_purser_messages_conversation_id")
        ),
    )
    op.create_index(
        op.f("ix_purser_messages_conversation_id"), "purser_messages", ["conversation_id"]
    )
    op.create_index(op.f("ix_purser_messages_tenant_id"), "purser_messages", ["tenant_id"])

    op.create_table(
        "memory_items",
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("scope_id", sa.Uuid(), nullable=True),
        sa.Column("scope_key", sa.String(length=64), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("structured", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("qdrant_point_id", sa.Uuid(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
        sa.Column("conflicts_with_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        *_timestamps(),
        *_audit(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "scope IN ('tenant', 'party', 'product', 'lane', 'user')",
            name=op.f("ck_memory_items_scope_valid"),
        ),
        sa.CheckConstraint(
            "kind IN ('fact', 'preference', 'procedure')", name=op.f("ck_memory_items_kind_valid")
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'confirmed', 'rejected', 'expired')",
            name=op.f("ck_memory_items_status_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('purser', 'learning', 'manual')", name=op.f("ck_memory_items_source_valid")
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name=op.f("ck_memory_items_confidence_range")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(provenance) = 'array'", name=op.f("ck_memory_items_provenance_array")
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from",
            name=op.f("ck_memory_items_validity"),
        ),
        sa.CheckConstraint(
            "(scope IN ('party', 'product', 'user')) = (scope_id IS NOT NULL)",
            name=op.f("ck_memory_items_scope_id_matches_scope"),
        ),
        sa.CheckConstraint(
            "(scope = 'lane') = (scope_key IS NOT NULL)", name=op.f("ck_memory_items_lane_has_key")
        ),
        sa.CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL)",
            name=op.f("ck_memory_items_confirmed_when_confirmed"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_items")),
        sa.UniqueConstraint("tenant_id", "dedupe_key", name=op.f("uq_memory_items_tenant_id")),
    )
    op.create_index(
        "ix_memory_items_scope", "memory_items", ["tenant_id", "scope", "scope_id", "status"]
    )
    op.create_index("ix_memory_items_status", "memory_items", ["tenant_id", "status", "created_at"])
    op.create_index(op.f("ix_memory_items_tenant_id"), "memory_items", ["tenant_id"])

    op.create_table(
        "skills",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("active_version_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        *_audit(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skills")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_skills_tenant_id")),
    )
    op.create_index(op.f("ix_skills_tenant_id"), "skills", ["tenant_id"])

    op.create_table(
        "skill_versions",
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("tool_allowlist", postgresql.ARRAY(sa.String(length=48)), nullable=False),
        sa.Column("examples", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("eval_suite_id", sa.String(length=80), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("eval_status", sa.String(length=16), nullable=False),
        sa.Column("eval_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        *_audit(),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'retired')", name=op.f("ck_skill_versions_status_valid")
        ),
        sa.CheckConstraint(
            "eval_status IN ('not_run', 'passed', 'failed')",
            name=op.f("ck_skill_versions_eval_status_valid"),
        ),
        # Defence in depth (ADR 0062): an active version passed its eval suite.
        sa.CheckConstraint(
            "status <> 'active' OR eval_status = 'passed'",
            name=op.f("ck_skill_versions_active_passed"),
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skills.id"],
            name=op.f("fk_skill_versions_skill_id_skills"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_versions")),
        sa.UniqueConstraint("skill_id", "version_no", name=op.f("uq_skill_versions_skill_id")),
    )
    op.create_index(op.f("ix_skill_versions_tenant_id"), "skill_versions", ["tenant_id"])

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    # FORCE RLS applies to the owner too: lift it for this cross-tenant cleanup only.
    for table in ("approvals", "autonomy_policies"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE action_type IN ('confirm_memory', 'adopt_rule')")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    _approval_checks(_ACTIONS_OLD, _NEVER_OLD)
