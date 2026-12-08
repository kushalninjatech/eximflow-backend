"""AG3 wave base: owner channel, approval tokens, voice notes and translation tables and switches

Revision ID: 0597
Revises: 0590
Create Date: 2026-12-08

Written by hand (#108, ADR 0463).

- AI switch keys `voice_notes`, `translation` (`ai_feature_settings.feature`).
- `memberships.phone_approval_limit_amount` / `_currency`: the most a member may approve with a
  phone button (NULL = no amount by button).
- `user_channels` (**global**, like `users`: no tenant, no RLS, the app may not DELETE): a user's
  linked personal number, found by the owner WhatsApp webhook before it knows the workspace.
- `member_channel_prefs`, `approval_action_tokens`, `translation_glossary`, `voice_notes`,
  `voice_note_proposals` (tenant, forced RLS). The plan's `voice_transcripts` is folded into
  `voice_notes.transcript`.

The feature CHECK is extended from what the database allows *now* (other modules add values in
parallel migrations), and the downgrade removes only the two values added here, deleting the rows
that use them first (as migration 0588).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import global_table_sql, tenant_rls_sql

revision: str = "0597"
down_revision: str | None = "0590"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FEATURES = ("voice_notes", "translation")
# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {("ai_feature_settings", "feature"): FEATURES}
TENANT_TABLES = (
    "member_channel_prefs",
    "approval_action_tokens",
    "translation_glossary",
    "voice_notes",
    "voice_note_proposals",
)
CHANNELS = ("whatsapp",)
TOKEN_ACTIONS = ("approve", "reject", "step_up")
ORIGINS = ("owner_app", "owner_whatsapp", "party_whatsapp", "upload")
NOTE_STATUSES = ("stored", "transcribing", "transcribed", "failed")
PROPOSAL_KINDS = ("task", "note", "memory", "reply", "question")
PROPOSAL_STATUSES = ("proposed", "accepted", "rejected")
E164 = r"^\+[1-9][0-9]{6,14}$"


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _timestamps() -> list[sa.Column[object]]:
    return [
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


def _tenant_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
    ]


def _audit_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def _version() -> sa.Column[object]:
    return sa.Column("version", sa.Integer(), server_default="1", nullable=False)


def _archived() -> sa.Column[object]:
    return sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)


def _fk(table: str, column: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{ref}.id"], name=op.f(f"fk_{table}_{column}_{ref}"), ondelete=ondelete
    )


def _check(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))

    t = "memberships"
    op.add_column(t, sa.Column("phone_approval_limit_amount", sa.Numeric(18, 4), nullable=True))
    op.add_column(t, sa.Column("phone_approval_limit_currency", sa.String(length=3), nullable=True))
    op.create_check_constraint(
        op.f(f"ck_{t}_phone_approval_limit_has_currency"),
        t,
        "(phone_approval_limit_amount IS NULL) = (phone_approval_limit_currency IS NULL)",
    )
    op.create_check_constraint(
        op.f(f"ck_{t}_phone_approval_limit_non_negative"),
        t,
        "phone_approval_limit_amount IS NULL OR phone_approval_limit_amount >= 0",
    )

    t = "user_channels"
    op.create_table(
        t,
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _version(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("address", sa.String(length=16), nullable=False),
        sa.Column("verification_hash", sa.String(length=64), nullable=True),
        sa.Column("verification_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verification_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opted_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locale", sa.String(length=16), nullable=True),
        sa.Column("active_tenant_id", sa.Uuid(), nullable=True),
        sa.Column("suspended_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        _check(t, "channel_valid", f"channel IN ({_in(CHANNELS)})"),
        _check(t, "address_e164", f"address ~ '{E164}'"),
        _check(
            t,
            "verification_pair",
            "(verification_hash IS NULL) = (verification_expires_at IS NULL)",
        ),
        _check(t, "attempts_non_negative", "verification_attempts >= 0"),
        _fk(t, "user_id", "users", "CASCADE"),
        _fk(t, "active_tenant_id", "tenants", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_user_id"), t, ["user_id"])
    op.create_index(
        "uq_user_channels_live_address",
        t,
        ["channel", "address"],
        unique=True,
        postgresql_where=sa.text("verified_at IS NOT NULL AND revoked_at IS NULL"),
    )
    op.create_index(
        "uq_user_channels_live_user",
        t,
        ["user_id", "channel"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    for statement in global_table_sql(t):
        op.execute(statement)

    t = "member_channel_prefs"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        _version(),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column(
            "kinds",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("quiet_hours_start", sa.Time(), nullable=True),
        sa.Column("quiet_hours_end", sa.Time(), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        _check(t, "channel_valid", f"channel IN ({_in(CHANNELS)})"),
        _check(t, "quiet_hours_pair", "(quiet_hours_start IS NULL) = (quiet_hours_end IS NULL)"),
        _fk(t, "membership_id", "memberships", "CASCADE"),
        sa.UniqueConstraint(
            "tenant_id", "membership_id", "channel", name=op.f(f"uq_{t}_tenant_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])

    t = "approval_action_tokens"
    op.create_table(
        t,
        *_tenant_columns(),
        sa.Column("approval_id", sa.Uuid(), nullable=False),
        sa.Column("approval_version", sa.Integer(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        _check(t, "action_valid", f"action IN ({_in(TOKEN_ACTIONS)})"),
        _check(t, "token_hash_hex", "token_hash ~ '^[0-9a-f]{64}$'"),
        _fk(t, "approval_id", "approvals", "CASCADE"),
        _fk(t, "membership_id", "memberships", "CASCADE"),
        sa.UniqueConstraint("token_hash", name=op.f(f"uq_{t}_token_hash")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_approval_action_tokens_approval", t, ["tenant_id", "approval_id"])

    t = "translation_glossary"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        _archived(),
        _version(),
        sa.Column("term", sa.String(length=200), nullable=False),
        sa.Column("language", sa.String(length=35), nullable=False),
        sa.Column("translation", sa.String(length=200), nullable=False),
        sa.Column("notes", sa.String(length=500), nullable=True),
        _check(t, "term_not_blank", "char_length(btrim(term)) > 0"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_translation_glossary_live_term",
        t,
        ["tenant_id", "language", "term"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    t = "voice_notes"
    op.create_table(
        t,
        *_tenant_columns(),
        *_audit_columns(),
        _archived(),
        _version(),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("recorded_by_membership_id", sa.Uuid(), nullable=True),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        # No foreign key: `messages` is range-partitioned.
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("language", sa.String(length=35), nullable=True),
        sa.Column("duration_seconds", sa.Numeric(8, 1), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("object_key", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="stored", nullable=False),
        sa.Column("failure_reason", sa.String(length=200), nullable=True),
        sa.Column("transcript", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "transcript_edited", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("subject_type", sa.String(length=40), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("untrusted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("billed_minutes", sa.Numeric(8, 1), nullable=True),
        _check(t, "origin_valid", f"origin IN ({_in(ORIGINS)})"),
        _check(t, "status_valid", f"status IN ({_in(NOTE_STATUSES)})"),
        _check(t, "subject_pair", "(subject_type IS NULL) = (subject_id IS NULL)"),
        _check(t, "failure_reason", "(status = 'failed') = (failure_reason IS NOT NULL)"),
        _check(
            t,
            "party_note_untrusted",
            "origin <> 'party_whatsapp' OR (untrusted AND party_id IS NOT NULL)",
        ),
        _check(
            t,
            "sizes_non_negative",
            "duration_seconds >= 0 AND size_bytes >= 0 "
            "AND (billed_minutes IS NULL OR billed_minutes >= 0)",
        ),
        _fk(t, "recorded_by_membership_id", "memberships", "SET NULL"),
        _fk(t, "party_id", "parties", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_voice_notes_tenant_created", t, ["tenant_id", "created_at"])
    op.create_index("ix_voice_notes_subject", t, ["tenant_id", "subject_type", "subject_id"])

    t = "voice_note_proposals"
    op.create_table(
        t,
        *_tenant_columns(),
        sa.Column("voice_note_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("subject_type", sa.String(length=40), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=True),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), server_default="proposed", nullable=False),
        sa.Column("result_type", sa.String(length=40), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("reject_reason", sa.String(length=500), nullable=True),
        _check(t, "kind_valid", f"kind IN ({_in(PROPOSAL_KINDS)})"),
        _check(t, "status_valid", f"status IN ({_in(PROPOSAL_STATUSES)})"),
        _check(t, "text_length", "char_length(text) BETWEEN 1 AND 2000"),
        _check(
            t, "confidence_range", "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)"
        ),
        _check(t, "subject_pair", "(subject_type IS NULL) = (subject_id IS NULL)"),
        _check(t, "result_pair", "(result_type IS NULL) = (result_id IS NULL)"),
        _check(t, "decided", "(status = 'proposed') = (decided_at IS NULL)"),
        _check(t, "reject_reason", "reject_reason IS NULL OR status = 'rejected'"),
        _fk(t, "voice_note_id", "voice_notes", "RESTRICT"),
        _fk(t, "assignee_user_id", "users", "SET NULL"),
        _fk(t, "decided_by", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index("ix_voice_note_proposals_note", t, ["tenant_id", "voice_note_id"])

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    # Dropping a table drops its indexes, constraints, grants and policy with it. Proposals go
    # before notes (`voice_note_proposals.voice_note_id` is a RESTRICT key).
    for table in (
        "voice_note_proposals",
        "voice_notes",
        "translation_glossary",
        "approval_action_tokens",
        "member_channel_prefs",
        "user_channels",
    ):
        op.drop_table(table)
    t = "memberships"
    op.drop_constraint(op.f(f"ck_{t}_phone_approval_limit_non_negative"), t, type_="check")
    op.drop_constraint(op.f(f"ck_{t}_phone_approval_limit_has_currency"), t, type_="check")
    op.drop_column(t, "phone_approval_limit_currency")
    op.drop_column(t, "phone_approval_limit_amount")
    # Rows only the values added here allow go first; then exactly those values leave the
    # constraint, and values other modules added stay.
    _unforced(
        "ai_feature_settings",
        f"DELETE FROM ai_feature_settings WHERE feature IN ({_in(FEATURES)})",
    )
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
