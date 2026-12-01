"""access and company setup: invitations, registrations, bank accounts, payment terms, roles

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-01

ADR 0077-0079.
- New tenant tables (forced RLS): `invitations`, `company_registrations`, `company_bank_accounts`,
  `party_bank_accounts`, `payment_terms`, `approval_limit_settings`. Bank-detail columns hold
  ciphertext (ADR 0067), written by the application.
- `tenants`: company profile (legal/trade name, registered address, signatories, logo and
  letterhead keys). `memberships.signature_key`. Parties: default Incoterm + place and payment
  term. Quotations and sales orders: payment term id + snapshot. Payments: the account credited.
- Roles: `ops` becomes `operations`; new `sales` and `purchasing`.
- `user_workspaces(user_id)`: the workspace switcher's lookup across tenants, owned by the
  scheduler role like the due-work functions; it returns tenant ids and roles, nothing else.
- Record subjects (0041) gain `company_registration` (comments, file links, interactions).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

NEW_TABLES = (
    "approval_limit_settings",
    "company_bank_accounts",
    "payment_terms",
    "invitations",
    "party_bank_accounts",
    "company_registrations",
)
OLD_ROLES = "'owner', 'admin', 'ops', 'finance', 'viewer'"
NEW_ROLES = "'owner', 'admin', 'sales', 'operations', 'purchasing', 'finance', 'viewer'"
INCOTERMS = "'EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP'"
# Record-framework subjects (migration 0041), plus company registrations: a registration's
# renewal tasks live on it, and it can carry files and notes (ADR 0078 amendment A1).
SUBJECTS_0041 = (
    "'party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', "
    "'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task'"
)
REGISTRATION_SUBJECT = "company_registration"
SUBJECTS = f"{SUBJECTS_0041}, '{REGISTRATION_SUBJECT}'"
SUBJECT_TABLES = ("comments", "file_links", "interactions")

USER_WORKSPACES = """
CREATE FUNCTION user_workspaces(p_user_id uuid)
RETURNS TABLE (tenant_id uuid, role text, status text)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT m.tenant_id, m.role::text, m.status::text FROM memberships m
    WHERE m.user_id = p_user_id
$$
"""
USER_WORKSPACES_SIG = "user_workspaces(uuid)"

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approval_limit_settings",
        sa.Column("role_limits", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("margin_floor_pct", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("payment_threshold_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("payment_threshold_currency", sa.String(length=3), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(payment_threshold_amount IS NULL) = (payment_threshold_currency IS NULL)",
            name=op.f("ck_approval_limit_settings_payment_threshold_has_currency"),
        ),
        sa.CheckConstraint(
            "margin_floor_pct IS NULL OR (margin_floor_pct >= -100 AND margin_floor_pct <= 100)",
            name=op.f("ck_approval_limit_settings_margin_floor_range"),
        ),
        sa.CheckConstraint(
            "payment_threshold_amount IS NULL OR payment_threshold_amount >= 0",
            name=op.f("ck_approval_limit_settings_payment_threshold_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_limit_settings")),
    )
    op.create_index(
        op.f("ix_approval_limit_settings_tenant_id"),
        "approval_limit_settings",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_approval_limit_settings_tenant", "approval_limit_settings", ["tenant_id"], unique=True
    )
    op.create_table(
        "company_bank_accounts",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("ad_code", sa.Text(), nullable=True),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("account_holder", sa.Text(), nullable=False),
        sa.Column("bank_name", sa.Text(), nullable=False),
        sa.Column("bank_address", sa.Text(), nullable=True),
        sa.Column("account_number", sa.Text(), nullable=True),
        sa.Column("iban", sa.Text(), nullable=True),
        sa.Column("swift_bic", sa.Text(), nullable=True),
        sa.Column("routing_code", sa.Text(), nullable=True),
        sa.Column("routing_type", sa.String(length=16), nullable=True),
        sa.Column("intermediary_bank", sa.Text(), nullable=True),
        sa.Column("intermediary_swift", sa.Text(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('current', 'eefc', 'savings', 'foreign_currency', 'other')",
            name=op.f("ck_company_bank_accounts_kind_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company_bank_accounts")),
    )
    op.create_index(
        op.f("ix_company_bank_accounts_tenant_id"),
        "company_bank_accounts",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_company_bank_accounts_default",
        "company_bank_accounts",
        ["tenant_id", "currency"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.create_table(
        "payment_terms",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_terms")),
    )
    op.create_index(
        op.f("ix_payment_terms_tenant_id"), "payment_terms", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_payment_terms_name",
        "payment_terms",
        ["tenant_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "invitations",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outbox_item_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(length=255), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'sales', 'operations', 'purchasing', 'finance', 'viewer')",
            name=op.f("ck_invitations_role_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sent', 'accepted', 'revoked', 'expired', 'failed')",
            name=op.f("ck_invitations_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_invitations_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_item_id"],
            ["outbox.id"],
            name=op.f("fk_invitations_outbox_item_id_outbox"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitations")),
    )
    op.create_index(op.f("ix_invitations_tenant_id"), "invitations", ["tenant_id"], unique=False)
    op.create_index(
        "uq_invitations_open_email",
        "invitations",
        ["tenant_id", "email"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'sent')"),
    )
    op.create_table(
        "party_bank_accounts",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("verification_status", sa.String(length=16), nullable=False),
        sa.Column("verified_by", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verification_method", sa.String(length=16), nullable=True),
        sa.Column("verification_note", sa.String(length=500), nullable=True),
        sa.Column("details_changed_by", sa.Uuid(), nullable=False),
        sa.Column("details_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("account_holder", sa.Text(), nullable=False),
        sa.Column("bank_name", sa.Text(), nullable=False),
        sa.Column("bank_address", sa.Text(), nullable=True),
        sa.Column("account_number", sa.Text(), nullable=True),
        sa.Column("iban", sa.Text(), nullable=True),
        sa.Column("swift_bic", sa.Text(), nullable=True),
        sa.Column("routing_code", sa.Text(), nullable=True),
        sa.Column("routing_type", sa.String(length=16), nullable=True),
        sa.Column("intermediary_bank", sa.Text(), nullable=True),
        sa.Column("intermediary_swift", sa.Text(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "verification_method IS NULL OR verification_method IN ('call_back', 'video_call', 'in_person', 'bank_letter', 'other')",
            name=op.f("ck_party_bank_accounts_verification_method_valid"),
        ),
        sa.CheckConstraint(
            "verification_status <> 'verified' OR (verified_by IS NOT NULL AND verified_at IS NOT NULL AND verified_by <> details_changed_by)",
            name=op.f("ck_party_bank_accounts_verified_by_second_person"),
        ),
        sa.CheckConstraint(
            "verification_status IN ('unverified', 'verified')",
            name=op.f("ck_party_bank_accounts_verification_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_bank_accounts_party_id_parties"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_bank_accounts")),
    )
    op.create_index(
        op.f("ix_party_bank_accounts_party_id"), "party_bank_accounts", ["party_id"], unique=False
    )
    op.create_index(
        op.f("ix_party_bank_accounts_tenant_id"), "party_bank_accounts", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_party_bank_accounts_default",
        "party_bank_accounts",
        ["tenant_id", "party_id", "currency"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.create_table(
        "company_registrations",
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("type_code", sa.String(length=32), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("issuer", sa.String(length=200), nullable=True),
        sa.Column("scope", sa.String(length=200), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("print_on_documents", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name=op.f("ck_company_registrations_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_company_registrations_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company_registrations")),
    )
    op.create_index(
        op.f("ix_company_registrations_tenant_id"),
        "company_registrations",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_company_registrations_valid_to",
        "company_registrations",
        ["tenant_id", "valid_to"],
        unique=False,
    )
    op.create_index(
        "uq_company_registrations_number",
        "company_registrations",
        ["tenant_id", "country", "type_code", "number"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.add_column("memberships", sa.Column("signature_key", sa.String(length=300), nullable=True))
    op.add_column("parties", sa.Column("default_incoterm", sa.String(length=3), nullable=True))
    op.add_column(
        "parties", sa.Column("default_incoterm_place", sa.String(length=200), nullable=True)
    )
    op.add_column("parties", sa.Column("payment_term_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_parties_payment_term_id_payment_terms"),
        "parties",
        "payment_terms",
        ["payment_term_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("payments_received", sa.Column("bank_account_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_payments_received_bank_account_id_company_bank_accounts"),
        "payments_received",
        "company_bank_accounts",
        ["bank_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("quotations", sa.Column("payment_term_id", sa.Uuid(), nullable=True))
    op.add_column(
        "quotations",
        sa.Column("payment_term_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_quotations_payment_term_id_payment_terms"),
        "quotations",
        "payment_terms",
        ["payment_term_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("sales_orders", sa.Column("payment_term_id", sa.Uuid(), nullable=True))
    op.add_column(
        "sales_orders",
        sa.Column("payment_term_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_sales_orders_payment_term_id_payment_terms"),
        "sales_orders",
        "payment_terms",
        ["payment_term_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("tenants", sa.Column("legal_name", sa.String(length=300), nullable=True))
    op.add_column("tenants", sa.Column("trade_name", sa.String(length=200), nullable=True))
    op.add_column(
        "tenants",
        sa.Column("registered_address", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "tenants",
        sa.Column(
            "signatories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("tenants", sa.Column("logo_key", sa.String(length=300), nullable=True))
    op.add_column("tenants", sa.Column("letterhead_key", sa.String(length=300), nullable=True))

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    op.drop_constraint(op.f("ck_memberships_role_valid"), "memberships", type_="check")
    # memberships has FORCE ROW LEVEL SECURITY: even its owner sees no rows without a tenant, so
    # lift it for this one statement (same transaction) and put it back.
    op.execute("ALTER TABLE memberships NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE memberships SET role = 'operations' WHERE role = 'ops'")
    op.execute("ALTER TABLE memberships FORCE ROW LEVEL SECURITY")
    op.create_check_constraint(
        op.f("ck_memberships_role_valid"), "memberships", f"role IN ({NEW_ROLES})"
    )
    op.create_check_constraint(
        op.f("ck_parties_default_incoterm_valid"),
        "parties",
        f"default_incoterm IS NULL OR default_incoterm IN ({INCOTERMS})",
    )

    for table in SUBJECT_TABLES:
        _subject_check(table, SUBJECTS)

    op.execute(f"GRANT SELECT ON memberships TO {SCHEDULER_ROLE}")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(USER_WORKSPACES)
    op.execute(f"ALTER FUNCTION {USER_WORKSPACES_SIG} OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {USER_WORKSPACES_SIG} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {USER_WORKSPACES_SIG} TO {APP_ROLE}")


def _subject_check(table: str, values: str) -> None:
    name = f"ck_{table}_subject_type_valid"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK (subject_type IN ({values}))")


def _delete_unforced(table: str, where: str) -> None:
    """Delete rows of every tenant: FORCE ROW LEVEL SECURITY hides them even from the owner, so
    lift it for this one statement (same transaction) and put it back."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {table} WHERE {where}")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    # Records about registrations go with the registrations.
    for table in SUBJECT_TABLES:
        _delete_unforced(table, f"subject_type = '{REGISTRATION_SUBJECT}'")
        _subject_check(table, SUBJECTS_0041)
    _delete_unforced("tasks", f"record_type = '{REGISTRATION_SUBJECT}'")
    op.execute(f"DROP FUNCTION IF EXISTS {USER_WORKSPACES_SIG}")
    op.execute(f"REVOKE SELECT ON memberships FROM {SCHEDULER_ROLE}")
    op.drop_constraint(op.f("ck_parties_default_incoterm_valid"), "parties", type_="check")
    op.drop_constraint(op.f("ck_memberships_role_valid"), "memberships", type_="check")
    # The roles 0031 knew: operations, sales and purchasing all become ops.
    op.execute("ALTER TABLE memberships NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "UPDATE memberships SET role = 'ops' WHERE role IN ('operations', 'sales', 'purchasing')"
    )
    op.execute("ALTER TABLE memberships FORCE ROW LEVEL SECURITY")
    op.create_check_constraint(
        op.f("ck_memberships_role_valid"), "memberships", f"role IN ({OLD_ROLES})"
    )
    op.drop_column("tenants", "letterhead_key")
    op.drop_column("tenants", "logo_key")
    op.drop_column("tenants", "signatories")
    op.drop_column("tenants", "registered_address")
    op.drop_column("tenants", "trade_name")
    op.drop_column("tenants", "legal_name")
    op.drop_constraint(
        op.f("fk_sales_orders_payment_term_id_payment_terms"), "sales_orders", type_="foreignkey"
    )
    op.drop_column("sales_orders", "payment_term_snapshot")
    op.drop_column("sales_orders", "payment_term_id")
    op.drop_constraint(
        op.f("fk_quotations_payment_term_id_payment_terms"), "quotations", type_="foreignkey"
    )
    op.drop_column("quotations", "payment_term_snapshot")
    op.drop_column("quotations", "payment_term_id")
    op.drop_constraint(
        op.f("fk_payments_received_bank_account_id_company_bank_accounts"),
        "payments_received",
        type_="foreignkey",
    )
    op.drop_column("payments_received", "bank_account_id")
    op.drop_constraint(
        op.f("fk_parties_payment_term_id_payment_terms"), "parties", type_="foreignkey"
    )
    op.drop_column("parties", "payment_term_id")
    op.drop_column("parties", "default_incoterm_place")
    op.drop_column("parties", "default_incoterm")
    op.drop_column("memberships", "signature_key")
    op.drop_index(
        "uq_company_registrations_number",
        table_name="company_registrations",
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_index("ix_company_registrations_valid_to", table_name="company_registrations")
    op.drop_index(op.f("ix_company_registrations_tenant_id"), table_name="company_registrations")
    op.drop_table("company_registrations")
    op.drop_index(
        "uq_party_bank_accounts_default",
        table_name="party_bank_accounts",
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.drop_index(op.f("ix_party_bank_accounts_tenant_id"), table_name="party_bank_accounts")
    op.drop_index(op.f("ix_party_bank_accounts_party_id"), table_name="party_bank_accounts")
    op.drop_table("party_bank_accounts")
    op.drop_index(
        "uq_invitations_open_email",
        table_name="invitations",
        postgresql_where=sa.text("status IN ('pending', 'sent')"),
    )
    op.drop_index(op.f("ix_invitations_tenant_id"), table_name="invitations")
    op.drop_table("invitations")
    op.drop_index(
        "uq_payment_terms_name",
        table_name="payment_terms",
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_index(op.f("ix_payment_terms_tenant_id"), table_name="payment_terms")
    op.drop_table("payment_terms")
    op.drop_index(
        "uq_company_bank_accounts_default",
        table_name="company_bank_accounts",
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.drop_index(op.f("ix_company_bank_accounts_tenant_id"), table_name="company_bank_accounts")
    op.drop_table("company_bank_accounts")
    op.drop_index("uq_approval_limit_settings_tenant", table_name="approval_limit_settings")
    op.drop_index(
        op.f("ix_approval_limit_settings_tenant_id"), table_name="approval_limit_settings"
    )
    op.drop_table("approval_limit_settings")
