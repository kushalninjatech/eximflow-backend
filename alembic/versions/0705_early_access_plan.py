"""early access plan: the free plan with a monthly AI credit grant

Revision ID: 0705
Revises: 0790
Create Date: 2026-12-10

Written by hand (ticket #707, ADR 0435 / ADR 0702).

- Widens the `billing_plan_entitlements.key` CHECK with `monthly_credit_grant` (AI credits granted
  each month, in `int_value`).
- Seeds plan `early_access` (not public, no trial), zero prices in USD and INR from 2026-12-01 and
  its entitlement `monthly_credit_grant = 1500`.

Global reference data only: `workspace_subscriptions` and the credit tables are FORCE RLS, so no
tenant rows are written here. The hourly cycle job is the backfill (its first run gives every
active workspace its subscription, account and this month's grant).

Downgrade removes the seeded rows (and any `early_access` subscription or `monthly_credit_grant`
entitlement added since) and restores the 0570 CHECK.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

from app.core.ids import new_id

revision: str = "0705"
down_revision: str | None = "0790"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "billing_plan_entitlements"
CHECK = "ck_billing_plan_entitlements_key_valid"
NEW_KEY = "monthly_credit_grant"
# Frozen copy of `BillingEntitlementKey` before this migration (0570).
OLD_KEYS = (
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
ENTITLEMENT_KEYS = (*OLD_KEYS, NEW_KEY)

PLAN = "early_access"
PLAN_ROW = {
    "code": PLAN,
    "name": "Early access",
    "description": "Free during early access, with monthly AI credits.",
    "interval": "month",
    "trial_days": 0,
    "is_public": False,
    "sort_order": 0,
}
EFFECTIVE_FROM = date(2026, 12, 1)
CURRENCIES = ("USD", "INR")
MONTHLY_GRANT = Decimal(1500)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _key_check(keys: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {CHECK}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} CHECK (key IN ({_in(keys)}))")


def upgrade() -> None:
    _key_check(ENTITLEMENT_KEYS)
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
        sa.column("effective_from", sa.Date),
    )
    entitlements = sa.table(
        TABLE,
        sa.column("plan_code", sa.String),
        sa.column("key", sa.String),
        sa.column("int_value", sa.Numeric(18, 4)),
        sa.column("bool_value", sa.Boolean),
    )
    op.bulk_insert(plans, [PLAN_ROW])
    op.bulk_insert(
        prices,
        [
            {
                "id": new_id(),
                "plan_code": PLAN,
                "currency": currency,
                "amount": Decimal(0),
                "effective_from": EFFECTIVE_FROM,
            }
            for currency in CURRENCIES
        ],
    )
    op.bulk_insert(
        entitlements,
        [{"plan_code": PLAN, "key": NEW_KEY, "int_value": MONTHLY_GRANT, "bool_value": None}],
    )


def downgrade() -> None:
    # FORCE RLS hides tenant rows even from the owner: lift it for this one statement.
    op.execute("ALTER TABLE workspace_subscriptions NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM workspace_subscriptions WHERE plan_code = '{PLAN}'")
    op.execute("ALTER TABLE workspace_subscriptions FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {TABLE} WHERE plan_code = '{PLAN}' OR key = '{NEW_KEY}'")
    op.execute(f"DELETE FROM billing_plan_prices WHERE plan_code = '{PLAN}'")
    op.execute(f"DELETE FROM billing_plans WHERE code = '{PLAN}'")
    _key_check(OLD_KEYS)
