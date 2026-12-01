"""Workspace setup gaps: two-factor policy, sign-up screening, onboarding progress

Revision ID: 0061
Revises: 0057
Create Date: 2026-12-02

ADRs 0119, 0120.
- `tenants`: `require_two_factor` (workspace policy, enforced from session claims), and the
  sign-up screening state (`screening_status` clear | review | cleared by a person, the matched
  jurisdiction, when and against which dated list it was screened).
- `signup_screenings`: global, append-only log of every refusal and review flag. A refused
  workspace never gets a tenant, so the record can't be tenant data; the app role may only read
  and insert.
- `onboarding_steps`: what a person recorded for an onboarding step (completed | skipped); tenant
  RLS.
- Backfill: existing workspaces whose country is on the 2026-12-02 list (whole-country entries:
  CU, IR, KP, RU, BY) are flagged `review`, never deleted or suspended, each with a log row.
  Region entries (Crimea, Sevastopol, Donetsk, Luhansk, Kherson, Zaporizhzhia) need the
  registered address and are picked up by the daily re-screen. The list is frozen here on purpose:
  later list changes reach existing workspaces through the re-screen, not this migration.

Downgrade drops what this revision added (the screening log goes with it).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import APP_ROLE, tenant_rls_sql

revision: str = "0061"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LIST_VERSION = "2026-12-02"
# Whole-country entries of app/packs/_global/sanctions.py on LIST_VERSION: code -> list action.
COUNTRIES = {"CU": "refuse", "IR": "refuse", "KP": "refuse", "RU": "refuse", "BY": "review"}

# A UUIDv7 from the backfill time (ADR 0006 §4), as in 0020.
_UUID7 = """
encode(
  set_byte(
    set_byte(
      overlay(uuid_send(gen_random_uuid())
              placing substring(int8send(floor(extract(epoch FROM now()) * 1000)::bigint) FROM 3)
              FROM 1 FOR 6),
      6, (get_byte(uuid_send(gen_random_uuid()), 6) & 15) | 112),
    8, (get_byte(uuid_send(gen_random_uuid()), 8) & 63) | 128),
  'hex')::uuid
"""


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column(
            "require_two_factor", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "tenants",
        sa.Column(
            "screening_status",
            sa.String(length=16),
            server_default=sa.text("'clear'"),
            nullable=False,
        ),
    )
    op.add_column("tenants", sa.Column("screening_jurisdiction", sa.String(length=8)))
    op.add_column("tenants", sa.Column("screened_at", sa.DateTime(timezone=True)))
    op.add_column("tenants", sa.Column("screening_list_version", sa.Date()))
    op.create_check_constraint(
        op.f("ck_tenants_screening_status_valid"),
        "tenants",
        "screening_status IN ('clear', 'review', 'cleared')",
    )

    op.create_table(
        "signup_screenings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("jurisdiction", sa.String(length=8), nullable=False),
        sa.Column("list_version", sa.Date(), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("region", sa.String(length=120), nullable=True),
        sa.Column("external_org_id", sa.String(length=255), nullable=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("workspace_name", sa.String(length=200), nullable=True),
        sa.CheckConstraint(
            "decision IN ('refused', 'review')", name=op.f("ck_signup_screenings_decision_valid")
        ),
        sa.CheckConstraint(
            "source IN ('signup', 'auth_webhook', 'profile', 'rescreen')",
            name=op.f("ck_signup_screenings_source_valid"),
        ),
        sa.CheckConstraint(
            "action IN ('refuse', 'review')", name=op.f("ck_signup_screenings_action_valid")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["tenants.id"],
            name=op.f("fk_signup_screenings_workspace_id_tenants"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signup_screenings")),
    )
    op.create_index(
        "ix_signup_screenings_external_org_id", "signup_screenings", ["external_org_id"]
    )
    op.create_index("ix_signup_screenings_workspace_id", "signup_screenings", ["workspace_id"])
    # Append-only evidence: the app reads and inserts, never changes or removes a decision.
    op.execute(f"GRANT SELECT, INSERT ON signup_screenings TO {APP_ROLE}")

    op.create_table(
        "onboarding_steps",
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("mark", sa.String(length=16), nullable=False),
        sa.Column("marked_by", sa.Uuid(), nullable=True),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint(
            "step IN ('company', 'registrations', 'bank', 'team', 'data_import', 'channels', "
            "'trade_lanes')",
            name=op.f("ck_onboarding_steps_step_valid"),
        ),
        sa.CheckConstraint(
            "mark IN ('completed', 'skipped')", name=op.f("ck_onboarding_steps_mark_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_steps")),
        sa.UniqueConstraint("tenant_id", "step", name="uq_onboarding_steps_tenant_step"),
    )
    op.create_index(op.f("ix_onboarding_steps_tenant_id"), "onboarding_steps", ["tenant_id"])
    for statement in tenant_rls_sql("onboarding_steps"):
        op.execute(statement)

    # Existing workspaces on the list: flagged for review, never deleted (ADR 0120).
    cases = " ".join(f"WHEN '{code}' THEN '{action}'" for code, action in COUNTRIES.items())
    codes = ", ".join(f"'{code}'" for code in COUNTRIES)
    op.execute(
        f"""
        INSERT INTO signup_screenings (
            id, decision, source, action, jurisdiction, list_version, country,
            external_org_id, workspace_id, workspace_name
        )
        SELECT {_UUID7}, 'review', 'rescreen', CASE country {cases} END, country,
               DATE '{LIST_VERSION}', country, external_org_id, id, name
        FROM tenants
        WHERE country IN ({codes}) AND status <> 'deleted'
        """
    )
    op.execute(
        f"""
        UPDATE tenants
        SET screening_status = 'review', screening_jurisdiction = country,
            screened_at = now(), screening_list_version = DATE '{LIST_VERSION}'
        WHERE country IN ({codes}) AND status <> 'deleted'
        """
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_onboarding_steps_tenant_id"), table_name="onboarding_steps")
    op.drop_table("onboarding_steps")
    op.drop_index("ix_signup_screenings_workspace_id", table_name="signup_screenings")
    op.drop_index("ix_signup_screenings_external_org_id", table_name="signup_screenings")
    op.drop_table("signup_screenings")
    op.drop_constraint(op.f("ck_tenants_screening_status_valid"), "tenants", type_="check")
    op.drop_column("tenants", "screening_list_version")
    op.drop_column("tenants", "screened_at")
    op.drop_column("tenants", "screening_jurisdiction")
    op.drop_column("tenants", "screening_status")
    op.drop_column("tenants", "require_two_factor")
