"""billing: plans, prices, entitlements (global reference) and workspace subscriptions (tenant)

Revision ID: 0570
Revises: 0355
Create Date: 2026-12-03

ADR 0435. Billing belongs to the global control plane (ADR 0003 §4), which does not exist yet, so
these tables live in the cell and hold no business data:

- `billing_plans`, `billing_plan_prices`, `billing_plan_entitlements`: global reference data, the
  app role reads only (`reference_table_sql`); migrations, the seed and the ops script write.
- `workspace_subscriptions`: tenant-owned, FORCE RLS (`tenant_rls_sql`), one row per workspace,
  written only by system code inside the tenant's transaction.
- `tenant_for_provider_subscription(provider, provider_subscription_id)`: a SECURITY DEFINER
  function owned by the scheduler role that returns a tenant id only, so a provider webhook (which
  arrives with no tenant) can find the workspace and then work inside its RLS transaction (the
  ADR 0009 §6 pattern of `tenant_for_composio_account`).

Seeds the placeholder catalogue (`starter`, `growth`, `scale`, monthly) with USD and INR prices,
seats and all nine meter allowances, and no feature flags. Every seeded value is a placeholder
until the owner sets real prices through the ops script.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

from app.core.ids import new_id
from app.db.rls import APP_ROLE, SCHEDULER_ROLE, reference_table_sql, tenant_rls_sql

revision: str = "0570"
down_revision: str | None = "0355"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums in app/core/billing_constants.py at the time of this migration.
INTERVALS = ("month", "year")
STATUSES = ("trialing", "active", "past_due", "cancelled")
PROVIDERS = ("fake", "stripe", "razorpay", "paddle")
ENTITLEMENT_KEYS = (
    "seats_included",
    "meter:document_pages_read",
    "meter:messages_analysed",
    "meter:ai_drafts",
    "meter:autonomous_actions",
    "meter:assistant_questions",
    "meter:voice_minutes",
    "meter:ai_managed_records",
    "meter:external_agent_calls",
    "meter:tracked_containers",
)

REFERENCE_TABLES = ("billing_plans", "billing_plan_prices", "billing_plan_entitlements")
TABLES = (*REFERENCE_TABLES, "workspace_subscriptions")

EFFECTIVE_FROM = date(2026, 12, 1)

TENANT_FOR_PROVIDER_SUBSCRIPTION = """
CREATE FUNCTION tenant_for_provider_subscription(p_provider text, p_subscription_id text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM workspace_subscriptions
    WHERE provider = p_provider AND provider_subscription_id = p_subscription_id
    LIMIT 1
$$
"""
LOOKUP_FN = "tenant_for_provider_subscription(text, text)"

# (code, name, description, interval, trial_days, is_public, sort_order)
PLANS = (
    ("starter", "Starter", None, "month", 14, True, 10),  # placeholder: owner sets real prices
    ("growth", "Growth", None, "month", 14, True, 20),  # placeholder: owner sets real prices
    ("scale", "Scale", None, "month", 14, True, 30),  # placeholder: owner sets real prices
)

# (plan_code, currency, amount, extra_seat_amount)
PRICES = (
    ("starter", "USD", "199.0000", "25.0000"),  # placeholder: owner sets real prices
    ("starter", "INR", "16999.0000", "1999.0000"),  # placeholder: owner sets real prices
    ("growth", "USD", "499.0000", "25.0000"),  # placeholder: owner sets real prices
    ("growth", "INR", "41999.0000", "1999.0000"),  # placeholder: owner sets real prices
    ("scale", "USD", "1499.0000", "20.0000"),  # placeholder: owner sets real prices
    ("scale", "INR", "124999.0000", "1499.0000"),  # placeholder: owner sets real prices
)

# (plan_code, key, int_value): quantities per month; None = unlimited. No feature flags yet.
ENTITLEMENTS: tuple[tuple[str, str, int | None], ...] = (
    ("starter", "seats_included", 3),  # placeholder: owner sets real prices
    ("starter", "meter:document_pages_read", 1000),  # placeholder: owner sets real prices
    ("starter", "meter:messages_analysed", 2000),  # placeholder: owner sets real prices
    ("starter", "meter:ai_drafts", 200),  # placeholder: owner sets real prices
    ("starter", "meter:autonomous_actions", 100),  # placeholder: owner sets real prices
    ("starter", "meter:assistant_questions", 300),  # placeholder: owner sets real prices
    ("starter", "meter:voice_minutes", 60),  # placeholder: owner sets real prices
    ("starter", "meter:ai_managed_records", 50),  # placeholder: owner sets real prices
    ("starter", "meter:external_agent_calls", 500),  # placeholder: owner sets real prices
    ("starter", "meter:tracked_containers", 25),  # placeholder: owner sets real prices
    ("growth", "seats_included", 10),  # placeholder: owner sets real prices
    ("growth", "meter:document_pages_read", 5000),  # placeholder: owner sets real prices
    ("growth", "meter:messages_analysed", 10000),  # placeholder: owner sets real prices
    ("growth", "meter:ai_drafts", 1000),  # placeholder: owner sets real prices
    ("growth", "meter:autonomous_actions", 1000),  # placeholder: owner sets real prices
    ("growth", "meter:assistant_questions", 2000),  # placeholder: owner sets real prices
    ("growth", "meter:voice_minutes", 300),  # placeholder: owner sets real prices
    ("growth", "meter:ai_managed_records", 300),  # placeholder: owner sets real prices
    ("growth", "meter:external_agent_calls", 5000),  # placeholder: owner sets real prices
    ("growth", "meter:tracked_containers", 150),  # placeholder: owner sets real prices
    ("scale", "seats_included", 30),  # placeholder: owner sets real prices
    ("scale", "meter:document_pages_read", None),  # placeholder: owner sets real prices
    ("scale", "meter:messages_analysed", None),  # placeholder: owner sets real prices
    ("scale", "meter:ai_drafts", None),  # placeholder: owner sets real prices
    ("scale", "meter:autonomous_actions", None),  # placeholder: owner sets real prices
    ("scale", "meter:assistant_questions", None),  # placeholder: owner sets real prices
    ("scale", "meter:voice_minutes", None),  # placeholder: owner sets real prices
    ("scale", "meter:ai_managed_records", None),  # placeholder: owner sets real prices
    ("scale", "meter:external_agent_calls", None),  # placeholder: owner sets real prices
    ("scale", "meter:tracked_containers", None),  # placeholder: owner sets real prices
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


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


def _create_tables() -> None:
    op.create_table(
        "billing_plans",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("interval", sa.String(length=10), nullable=False),
        sa.Column("trial_days", sa.Integer(), server_default=sa.text("14"), nullable=False),
        sa.Column("is_public", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_billing_plans")),
        _ck("billing_plans", "code_format", "code ~ '^[a-z0-9_]+$'"),
        _ck("billing_plans", "interval_valid", f"interval IN ({_in(INTERVALS)})"),
        _ck("billing_plans", "trial_days_not_negative", "trial_days >= 0"),
    )
    op.create_table(
        "billing_plan_prices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("plan_code", sa.String(length=40), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column(
            "extra_seat_amount", sa.Numeric(18, 4), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billing_plan_prices")),
        sa.ForeignKeyConstraint(
            ["plan_code"],
            ["billing_plans.code"],
            name=op.f("fk_billing_plan_prices_plan_code_billing_plans"),
        ),
        sa.UniqueConstraint(
            "plan_code",
            "currency",
            "effective_from",
            name=op.f("uq_billing_plan_prices_plan_code"),
        ),
        _ck("billing_plan_prices", "currency_format", "currency ~ '^[A-Z]{3}$'"),
        _ck("billing_plan_prices", "amount_not_negative", "amount >= 0"),
        _ck("billing_plan_prices", "extra_seat_amount_not_negative", "extra_seat_amount >= 0"),
    )
    op.create_table(
        "billing_plan_entitlements",
        sa.Column("plan_code", sa.String(length=40), nullable=False),
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("int_value", sa.Numeric(18, 4), nullable=True),
        sa.Column("bool_value", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("plan_code", "key", name=op.f("pk_billing_plan_entitlements")),
        sa.ForeignKeyConstraint(
            ["plan_code"],
            ["billing_plans.code"],
            name=op.f("fk_billing_plan_entitlements_plan_code_billing_plans"),
        ),
        _ck("billing_plan_entitlements", "key_valid", f"key IN ({_in(ENTITLEMENT_KEYS)})"),
        _ck(
            "billing_plan_entitlements",
            "int_value_not_negative",
            "int_value IS NULL OR int_value >= 0",
        ),
        _ck(
            "billing_plan_entitlements",
            "value_shape",
            "(key LIKE 'feature:%' AND int_value IS NULL AND bool_value IS NOT NULL)"
            " OR (key NOT LIKE 'feature:%' AND bool_value IS NULL)",
        ),
    )
    op.create_table(
        "workspace_subscriptions",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("plan_code", sa.String(length=40), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "cancel_at_period_end", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("past_due_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extra_seats", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("billing_email", sa.String(length=320), nullable=True),
        sa.Column("tax_registration_id", sa.Uuid(), nullable=True),
        sa.Column(
            "provider", sa.String(length=20), server_default=sa.text("'fake'"), nullable=False
        ),
        sa.Column("provider_customer_id", sa.String(length=255), nullable=True),
        sa.Column("provider_subscription_id", sa.String(length=255), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_subscriptions")),
        sa.ForeignKeyConstraint(
            ["plan_code"],
            ["billing_plans.code"],
            name=op.f("fk_workspace_subscriptions_plan_code_billing_plans"),
        ),
        sa.ForeignKeyConstraint(
            ["tax_registration_id"],
            ["company_registrations.id"],
            # The convention's name, truncated by SQLAlchemy to Postgres' 63 characters.
            name=op.f("fk_workspace_subscriptions_tax_registration_id_company__c93c"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_workspace_subscriptions_tenant_id")),
        _ck("workspace_subscriptions", "currency_format", "currency ~ '^[A-Z]{3}$'"),
        _ck("workspace_subscriptions", "status_valid", f"status IN ({_in(STATUSES)})"),
        _ck("workspace_subscriptions", "provider_valid", f"provider IN ({_in(PROVIDERS)})"),
        _ck("workspace_subscriptions", "extra_seats_not_negative", "extra_seats >= 0"),
        _ck(
            "workspace_subscriptions",
            "period_order",
            "current_period_start IS NULL OR current_period_end IS NULL"
            " OR current_period_end > current_period_start",
        ),
    )
    op.create_index(
        "uq_workspace_subscriptions_provider_subscription",
        "workspace_subscriptions",
        ["provider", "provider_subscription_id"],
        unique=True,
        postgresql_where=sa.text("provider_subscription_id IS NOT NULL"),
    )


def _seed() -> None:
    plans = sa.table(
        "billing_plans",
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("description", sa.Text),
        sa.column("interval", sa.String),
        sa.column("trial_days", sa.Integer),
        sa.column("is_public", sa.Boolean),
        sa.column("sort_order", sa.Integer),
    )
    prices = sa.table(
        "billing_plan_prices",
        sa.column("id", sa.Uuid),
        sa.column("plan_code", sa.String),
        sa.column("currency", sa.CHAR(3)),
        sa.column("amount", sa.Numeric(18, 4)),
        sa.column("extra_seat_amount", sa.Numeric(18, 4)),
        sa.column("effective_from", sa.Date),
    )
    entitlements = sa.table(
        "billing_plan_entitlements",
        sa.column("plan_code", sa.String),
        sa.column("key", sa.String),
        sa.column("int_value", sa.Numeric(18, 4)),
        sa.column("bool_value", sa.Boolean),
    )
    op.bulk_insert(
        plans,
        [
            {
                "code": code,
                "name": name,
                "description": description,
                "interval": interval,
                "trial_days": trial_days,
                "is_public": is_public,
                "sort_order": sort_order,
            }
            for code, name, description, interval, trial_days, is_public, sort_order in PLANS
        ],
    )
    op.bulk_insert(
        prices,
        [
            {
                "id": new_id(),
                "plan_code": plan_code,
                "currency": currency,
                "amount": Decimal(amount),
                "extra_seat_amount": Decimal(extra),
                "effective_from": EFFECTIVE_FROM,
            }
            for plan_code, currency, amount, extra in PRICES
        ],
    )
    op.bulk_insert(
        entitlements,
        [
            {
                "plan_code": plan_code,
                "key": key,
                "int_value": None if value is None else Decimal(value),
                "bool_value": None,
            }
            for plan_code, key, value in ENTITLEMENTS
        ],
    )


def upgrade() -> None:
    _create_tables()
    for table in REFERENCE_TABLES:
        for stmt in reference_table_sql(table):
            op.execute(stmt)
    for stmt in tenant_rls_sql("workspace_subscriptions"):
        op.execute(stmt)
    # Provider webhooks resolve their workspace without a tenant session. The function returns the
    # tenant id only, never row contents; the scheduler role owns it (it bypasses RLS) and may
    # create nothing else.
    op.execute(f"GRANT SELECT ON workspace_subscriptions TO {SCHEDULER_ROLE}")
    op.execute(TENANT_FOR_PROVIDER_SUBSCRIPTION)
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION {LOOKUP_FN} OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {LOOKUP_FN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LOOKUP_FN} TO {APP_ROLE}")
    _seed()


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {LOOKUP_FN}")
    op.execute(f"REVOKE ALL ON workspace_subscriptions FROM {SCHEDULER_ROLE}")
    for table in reversed(TABLES):
        op.drop_table(table)
