"""autonomy gates: approval provenance and reason codes, policy caps and demotion, AI workspace
settings

Revision ID: 0122
Revises: 0461
Create Date: 2026-12-03

ADR 0213 (part 1 of AG1.3, implements ADR 0210 §5.1-5.3).

- `approvals` gains `trigger_provenance`, `content_provenance`, `reject_reason_code` and
  `decided_via` (all NULL for older rows; CHECKed against frozen copies of their StrEnums) and an
  index on the exact policy key for gate evidence.
- `autonomy_policies` gains `max_auto_per_day` (> 0), `demoted_at` and `demoted_reason`.
- `ai_workspace_settings` (tenant RLS, one row per tenant, versioned): the daily cap on automatic
  outward actions, the anomaly hold, the digest schedule and the desk case budget.
- `approvals.route_reason` gains `untrusted_trigger`, `ai_free_text` and `no_gate`. The CHECK is
  extended from what the database allows *now* (other modules add values from the same parent)
  and the downgrade narrows it by exactly these values. `approvals.risk_flags` has no CHECK
  (scanner finding codes are open), so the new risk flags need no constraint change.
- Gate reset: every policy above `always_ask` was raised before gates existed, so without
  evidence. Each is lowered to `always_ask` with `demoted_reason = 'gate_reset'`; a person raises
  it again through the gate. The downgrade does not raise levels back (lowering is always safe).

FORCE ROW LEVEL SECURITY hides rows even from the owner, so statements over every tenant's rows
lift it for themselves inside this migration's transaction and put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0122"
down_revision: str | None = "0461"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums at the time of this migration.
PROVENANCES = (
    "person",
    "master_data",
    "deterministic",
    "external_system",
    "ai_trusted_input",
    "ai_untrusted_input",
)
CONTENT_PROVENANCES = ("template", "ai_text", "ai_text_untrusted_context", "person")
REJECT_REASON_CODES = (
    "wrong_recipient",
    "wrong_record",
    "wrong_fact",
    "wrong_language",
    "duplicate",
    "not_needed",
    "tone",
    "other",
)
DECIDED_VIA = ("web", "app", "whatsapp", "mcp")
DIGESTS = ("off", "daily", "twice_daily", "weekly")

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("approvals", "route_reason"): ("untrusted_trigger", "ai_free_text", "no_gate"),
}
# On downgrade, approvals keep their history with the nearest older reason.
OLDER_REASON = {
    "untrusted_trigger": "risk_flags",
    "ai_free_text": "risk_flags",
    "no_gate": "always_ask",
}

APPROVAL_COLUMNS: dict[str, tuple[int, tuple[str, ...]]] = {
    "trigger_provenance": (32, PROVENANCES),
    "content_provenance": (40, CONTENT_PROVENANCES),
    "reject_reason_code": (32, REJECT_REASON_CODES),
    "decided_via": (16, DECIDED_VIA),
}
POLICY_KEY_INDEX = "ix_approvals_policy_key"
SETTINGS = "ai_workspace_settings"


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


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    for column, (length, values) in APPROVAL_COLUMNS.items():
        op.add_column("approvals", sa.Column(column, sa.String(length=length), nullable=True))
        op.create_check_constraint(
            op.f(_name("approvals", column)),
            "approvals",
            f"{column} IS NULL OR {column} IN ({_in(values)})",
        )
    op.create_index(
        POLICY_KEY_INDEX,
        "approvals",
        ["tenant_id", "automation", "action_type", "recipient_class", "decided_at"],
        unique=False,
    )

    op.add_column("autonomy_policies", sa.Column("max_auto_per_day", sa.Integer(), nullable=True))
    op.add_column(
        "autonomy_policies",
        sa.Column("demoted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "autonomy_policies", sa.Column("demoted_reason", sa.String(length=32), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_autonomy_policies_max_auto_per_day_positive"),
        "autonomy_policies",
        "max_auto_per_day IS NULL OR max_auto_per_day > 0",
    )
    # Gate reset (ADR 0213): no level above always_ask survives without gate evidence.
    _unforced(
        "autonomy_policies",
        "UPDATE autonomy_policies SET level = 'always_ask', demoted_at = now(),"
        " demoted_reason = 'gate_reset', version = version + 1, updated_at = now()"
        " WHERE level <> 'always_ask'",
    )

    op.create_table(
        SETTINGS,
        sa.Column("daily_auto_cap", sa.Integer(), server_default=sa.text("100"), nullable=False),
        sa.Column("anomaly_hold", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "digest", sa.String(length=16), server_default=sa.text("'daily'"), nullable=False
        ),
        sa.Column(
            "desk_case_budget_usd",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "daily_auto_cap >= 1 AND daily_auto_cap <= 1000",
            name=op.f("ck_ai_workspace_settings_daily_auto_cap_range"),
        ),
        sa.CheckConstraint(
            f"digest IN ({_in(DIGESTS)})", name=op.f("ck_ai_workspace_settings_digest_valid")
        ),
        sa.CheckConstraint(
            "desk_case_budget_usd >= 0",
            name=op.f("ck_ai_workspace_settings_desk_case_budget_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_workspace_settings")),
    )
    op.create_index(op.f("ix_ai_workspace_settings_tenant_id"), SETTINGS, ["tenant_id"])
    op.create_index("uq_ai_workspace_settings_tenant", SETTINGS, ["tenant_id"], unique=True)
    for stmt in tenant_rls_sql(SETTINGS):
        op.execute(stmt)

    for (table, column), values in ADDED.items():
        live = _live_values(table, column)
        _set(table, column, (*live, *(v for v in values if v not in live)))


def downgrade() -> None:
    # Rows only the values added here allow go first, then exactly those values leave the CHECK.
    _unforced(
        "approvals",
        *(
            f"UPDATE approvals SET route_reason = '{older}' WHERE route_reason = '{added}'"
            for added, older in OLDER_REASON.items()
        ),
    )
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))

    op.execute(f"DROP TABLE IF EXISTS {SETTINGS} CASCADE")

    op.drop_constraint(
        op.f("ck_autonomy_policies_max_auto_per_day_positive"), "autonomy_policies", type_="check"
    )
    for column in ("demoted_reason", "demoted_at", "max_auto_per_day"):
        op.drop_column("autonomy_policies", column)

    op.drop_index(POLICY_KEY_INDEX, table_name="approvals")
    for column in reversed(APPROVAL_COLUMNS):
        op.drop_constraint(op.f(_name("approvals", column)), "approvals", type_="check")
        op.drop_column("approvals", column)
