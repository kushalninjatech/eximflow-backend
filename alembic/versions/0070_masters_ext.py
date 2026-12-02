"""masters-ext: legal entities, locations, party merges, KYC files, credit limits and holds

Revision ID: 0070
Revises: 0060
Create Date: 2026-12-02

ADRs 0130-0132 (P1-W1).

- `legal_entities` (tenant): one default entity per workspace, created here from each tenant's
  company profile, by provisioning for new workspaces, and on demand by
  `default_legal_entity(tenant)`. `membership_entities` limits members to entities;
  `intercompany_links` pairs a sale by one entity with the purchase by another.
- `entity_id` (NOT NULL) on every transactional header (order advances, outgoing payments,
  samples, buyer POs and LC terms sheets included), backfilled to the default entity; a
  `BEFORE INSERT` trigger (`set_entity_id`) fills it from the row's parent, else the caller's
  chosen entity (`app.entity_id`), else the default entity.
- `locations` (tenant); registrations gain `location_id`; sales orders reference ship-from and
  bill-from locations, purchase orders a ship-to location; goods receipts' and lots' `location_id`
  become foreign keys (NOT VALID: older rows predate locations); `check_location_entity` keeps the
  location live and in the record's entity.
- `numbering_series.entity_id`: an entity's own series beside the workspace's.
- Company bank accounts: one default per entity and currency.
- `parties.merged_into_id`/`merged_at`, `party_merges`; `party_kyc_documents`;
  `party_credit_limits`, `sales_order_credit_holds`.
- Notification kind `expiry_reminder`, added to the CHECK the database allows *now* (other
  modules extend it in parallel); the downgrade removes only that value.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0070"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "legal_entities",
    "party_credit_limits",
    "party_merges",
    "locations",
    "membership_entities",
    "sales_order_credit_holds",
    "intercompany_links",
    "party_kyc_documents",
)

# Tables whose rows belong to an entity, with the parents (table, column) the entity comes from,
# tried in order (ADR 0130 §2). `locations` is created above with its column.
SCOPED: dict[str, tuple[tuple[str, str], ...]] = {
    "requirements": (),
    "quotations": (("quotations", "supersedes_id"), ("requirements", "requirement_id")),
    "sales_orders": (("quotations", "quotation_id"), ("requirements", "requirement_id")),
    "purchase_orders": (("sales_orders", "sales_order_id"),),
    "letters_of_credit": (("sales_orders", "sales_order_id"), ("shipments", "shipment_id")),
    "shipments": (("sales_orders", "sales_order_id"), ("letters_of_credit", "lc_id")),
    "invoices": (("shipments", "shipment_id"), ("sales_orders", "sales_order_id")),
    "invoice_notes": (("invoices", "invoice_id"),),
    "company_bank_accounts": (),
    "payments_received": (("company_bank_accounts", "bank_account_id"),),
    "inward_remittances": (("payments_received", "payment_id"),),
    "customs_jobs": (("shipments", "shipment_id"),),
    "customs_declarations": (("shipments", "shipment_id"),),
    "bank_submissions": (
        ("letters_of_credit", "lc_id"),
        ("company_bank_accounts", "credit_account_id"),
    ),
    "incentive_claims": (("shipments", "shipment_id"), ("invoices", "invoice_id")),
    "company_registrations": (("locations", "location_id"),),
    # Created before 0070 in the chain (money-gaps, sell-extras).
    "order_advances": (("sales_orders", "sales_order_id"), ("payments_received", "payment_id")),
    "outgoing_payments": (
        ("purchase_orders", "purchase_order_id"),
        ("company_bank_accounts", "bank_account_id"),
    ),
    "samples": (("quotations", "quotation_id"), ("requirements", "requirement_id")),
    "buyer_purchase_orders": (("sales_orders", "sales_order_id"),),
    "lc_terms_sheets": (("sales_orders", "sales_order_id"),),
    # Buy-stock (0073): a receipt and a bill follow their purchase order, a lot its receipt, else
    # its location (opening stock). Lot allocations and stock movements follow their lot.
    "goods_receipts": (("purchase_orders", "purchase_order_id"),),
    "lots": (("goods_receipts", "goods_receipt_id"), ("locations", "location_id")),
    "vendor_bills": (("purchase_orders", "purchase_order_id"),),
}
TRIGGER_ONLY: dict[str, tuple[tuple[str, str], ...]] = {"locations": ()}

# Location references that must stay inside the record's entity.
LOCATION_REFS: dict[str, tuple[str, ...]] = {
    "sales_orders": ("ship_from_location_id", "bill_from_location_id"),
    "purchase_orders": ("ship_to_location_id",),
    "company_registrations": ("location_id",),
    "goods_receipts": ("location_id",),
    "lots": ("location_id",),
}
# Buy-stock's location columns, plain UUIDs until locations existed: foreign keys now. NOT VALID:
# rows written before 0070 named locations that couldn't exist yet; every new write is checked.
STOCK_LOCATION_FKS = ("goods_receipts", "lots")

NOTIFICATION_KIND = ("notifications", "kind")
ADDED_KINDS = ("expiry_reminder",)

ORPHAN_DEFAULTS = """
    INSERT INTO legal_entities (id, tenant_id, code, legal_name, country, base_currency,
                                timezone, fiscal_year_start_month, is_default, version)
    SELECT eximflow_uuid_v7(), r.tenant_id, 'MAIN', 'Default entity', 'ZZ', 'XXX', 'UTC', 1,
           true, 1
    FROM (SELECT DISTINCT tenant_id FROM {table}) AS r
    WHERE NOT EXISTS (
        SELECT 1 FROM legal_entities le WHERE le.tenant_id = r.tenant_id AND le.is_default
    )
"""

FUNCTIONS = (
    # UUIDv7 in SQL (ADR 0006), for the default entity created on demand: the 48-bit Unix time in
    # milliseconds over a random v4 UUID, version nibble set to 7 (the variant bits stay RFC 4122).
    """
    CREATE FUNCTION eximflow_uuid_v7() RETURNS uuid
    LANGUAGE plpgsql VOLATILE AS $$
    DECLARE
        u bytea := uuid_send(gen_random_uuid());
        ts bytea := substring(int8send(floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint)
                              FROM 3);
    BEGIN
        u := overlay(u PLACING ts FROM 1 FOR 6);
        u := set_byte(u, 6, (get_byte(u, 6) & 15) | 112);
        RETURN encode(u, 'hex')::uuid;
    END $$
    """,
    # The workspace's default entity; created from the tenant's company profile when missing.
    # Runs as the caller, inside its tenant (RLS applies).
    """
    CREATE FUNCTION default_legal_entity(p_tenant uuid) RETURNS uuid
    LANGUAGE plpgsql VOLATILE AS $$
    DECLARE
        found uuid;
    BEGIN
        SELECT id INTO found FROM legal_entities WHERE tenant_id = p_tenant AND is_default;
        IF found IS NOT NULL THEN
            RETURN found;
        END IF;
        INSERT INTO legal_entities (id, tenant_id, code, legal_name, trade_name,
                                    registered_address, country, base_currency, timezone,
                                    fiscal_year_start_month, is_default, version)
        SELECT eximflow_uuid_v7(), t.id, upper(t.country), COALESCE(t.legal_name, t.name),
               t.trade_name, t.registered_address, t.country, t.base_currency, t.timezone,
               t.fiscal_year_start_month, true, 1
        FROM tenants t WHERE t.id = p_tenant
        ON CONFLICT (tenant_id) WHERE is_default DO NOTHING;
        SELECT id INTO found FROM legal_entities WHERE tenant_id = p_tenant AND is_default;
        RETURN found;
    END $$
    """,
    # BEFORE INSERT: the given entity, else the first parent's, else the caller's chosen one,
    # else the default. Arguments: (parent table, foreign-key column) pairs.
    """
    CREATE FUNCTION set_entity_id() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE
        i int := 0;
        row_json jsonb;
        parent uuid;
        found uuid;
    BEGIN
        IF NEW.entity_id IS NOT NULL THEN
            RETURN NEW;
        END IF;
        row_json := to_jsonb(NEW);
        WHILE i < TG_NARGS LOOP
            parent := (row_json ->> TG_ARGV[i + 1])::uuid;
            IF parent IS NOT NULL THEN
                EXECUTE format('SELECT entity_id FROM %I WHERE id = $1', TG_ARGV[i])
                    INTO found USING parent;
                IF found IS NOT NULL THEN
                    NEW.entity_id := found;
                    RETURN NEW;
                END IF;
            END IF;
            i := i + 2;
        END LOOP;
        NEW.entity_id := COALESCE(
            NULLIF(current_setting('app.entity_id', true), '')::uuid,
            default_legal_entity(NEW.tenant_id)
        );
        RETURN NEW;
    END $$
    """,
    # A referenced location must be live and belong to the record's entity. Arguments: the
    # location columns. On update only the columns that changed are checked.
    """
    CREATE FUNCTION check_location_entity() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE
        i int := 0;
        loc uuid;
    BEGIN
        WHILE i < TG_NARGS LOOP
            loc := (to_jsonb(NEW) ->> TG_ARGV[i])::uuid;
            IF loc IS NOT NULL AND (
                TG_OP = 'INSERT' OR (to_jsonb(OLD) ->> TG_ARGV[i]) IS DISTINCT FROM loc::text
            ) THEN
                IF NOT EXISTS (
                    SELECT 1 FROM locations l
                    WHERE l.id = loc AND l.entity_id = NEW.entity_id AND l.archived_at IS NULL
                ) THEN
                    RAISE EXCEPTION 'location % is not a live location of entity %',
                        loc, NEW.entity_id
                        USING ERRCODE = 'foreign_key_violation',
                              CONSTRAINT = 'location_entity';
                END IF;
            END IF;
            i := i + 1;
        END LOOP;
        RETURN NEW;
    END $$
    """,
)


def _check_name(table: str, column: str) -> str:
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
            {"name": _check_name(table, column), "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set_check(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    name = _check_name(table, column)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed}))")


def _unforced(tables: Sequence[str], *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    for table in tables:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    for table in tables:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _trigger_args(parents: Sequence[tuple[str, str]]) -> str:
    return ", ".join(f"'{part}'" for pair in parents for part in pair)


def _entity_trigger(table: str, parents: Sequence[tuple[str, str]]) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_entity BEFORE INSERT ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION set_entity_id({_trigger_args(parents)})"
    )


def upgrade() -> None:
    op.create_table(
        "legal_entities",
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("legal_name", sa.String(length=300), nullable=False),
        sa.Column("trade_name", sa.String(length=200), nullable=True),
        sa.Column("registered_address", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("fiscal_year_start_month", sa.Integer(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "code ~ '^[A-Z0-9][A-Z0-9-]{0,11}$'", name=op.f("ck_legal_entities_code_format")
        ),
        sa.CheckConstraint(
            "NOT (is_default AND archived_at IS NOT NULL)",
            name=op.f("ck_legal_entities_default_live"),
        ),
        sa.CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12",
            name=op.f("ck_legal_entities_fiscal_year_start_month_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_legal_entities_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legal_entities")),
    )
    op.create_index(
        op.f("ix_legal_entities_tenant_id"), "legal_entities", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_legal_entities_code",
        "legal_entities",
        ["tenant_id", "code"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "uq_legal_entities_default",
        "legal_entities",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_index(
        "uq_legal_entities_party",
        "legal_entities",
        ["tenant_id", "party_id"],
        unique=True,
        postgresql_where=sa.text("party_id IS NOT NULL AND archived_at IS NULL"),
    )
    op.create_table(
        "party_credit_limits",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("insurer_name", sa.String(length=200), nullable=True),
        sa.Column("policy_reference", sa.String(length=100), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("conditions", sa.Text(), nullable=True),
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
            "source <> 'credit_insurer' OR insurer_name IS NOT NULL",
            name=op.f("ck_party_credit_limits_insurer_named"),
        ),
        sa.CheckConstraint(
            "source IN ('internal', 'credit_insurer')",
            name=op.f("ck_party_credit_limits_source_valid"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_party_credit_limits_amount_positive")),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name=op.f("ck_party_credit_limits_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_credit_limits_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_credit_limits")),
    )
    op.create_index(
        "ix_party_credit_limits_party",
        "party_credit_limits",
        ["tenant_id", "party_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_party_credit_limits_tenant_id"), "party_credit_limits", ["tenant_id"], unique=False
    )
    op.create_table(
        "party_merges",
        sa.Column("source_party_id", sa.Uuid(), nullable=False),
        sa.Column("target_party_id", sa.Uuid(), nullable=False),
        sa.Column("merged_by", sa.Uuid(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("field_choices", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("moved", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("conflicts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "source_party_id <> target_party_id", name=op.f("ck_party_merges_two_parties")
        ),
        sa.ForeignKeyConstraint(
            ["source_party_id"],
            ["parties.id"],
            name=op.f("fk_party_merges_source_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_party_id"],
            ["parties.id"],
            name=op.f("fk_party_merges_target_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_merges")),
    )
    op.create_index(
        "ix_party_merges_target", "party_merges", ["tenant_id", "target_party_id"], unique=False
    )
    op.create_index(op.f("ix_party_merges_tenant_id"), "party_merges", ["tenant_id"], unique=False)
    op.create_index(
        "uq_party_merges_source", "party_merges", ["tenant_id", "source_party_id"], unique=True
    )
    op.create_table(
        "locations",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("line1", sa.String(length=300), nullable=False),
        sa.Column("line2", sa.String(length=300), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=False),
        sa.Column("region", sa.String(length=120), nullable=True),
        sa.Column("postal_code", sa.String(length=32), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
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
            "kind IN ('head_office', 'branch', 'plant', 'warehouse', 'other')",
            name=op.f("ck_locations_kind_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_locations_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_locations")),
    )
    op.create_index(op.f("ix_locations_entity_id"), "locations", ["entity_id"], unique=False)
    op.create_index(op.f("ix_locations_tenant_id"), "locations", ["tenant_id"], unique=False)
    op.create_index(
        "uq_locations_code",
        "locations",
        ["tenant_id", "code"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "membership_entities",
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_membership_entities_entity_id_legal_entities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_membership_entities_membership_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_membership_entities")),
        sa.UniqueConstraint(
            "membership_id", "entity_id", name=op.f("uq_membership_entities_membership_id")
        ),
    )
    op.create_index(
        op.f("ix_membership_entities_entity_id"), "membership_entities", ["entity_id"], unique=False
    )
    op.create_index(
        op.f("ix_membership_entities_membership_id"),
        "membership_entities",
        ["membership_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_membership_entities_tenant_id"), "membership_entities", ["tenant_id"], unique=False
    )
    op.create_table(
        "sales_order_credit_holds",
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("order_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("exposure_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("limit_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("over_by", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("limit_id", sa.Uuid(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=1000), nullable=True),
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
            "reason IN ('over_limit', 'fx_rate_missing')",
            name=op.f("ck_sales_order_credit_holds_reason_valid"),
        ),
        sa.CheckConstraint(
            "status = 'pending' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name=op.f("ck_sales_order_credit_holds_decided"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name=op.f("ck_sales_order_credit_holds_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["limit_id"],
            ["party_credit_limits.id"],
            name=op.f("fk_sales_order_credit_holds_limit_id_party_credit_limits"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_sales_order_credit_holds_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_sales_order_credit_holds_sales_order_id_sales_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_order_credit_holds")),
    )
    op.create_index(
        op.f("ix_sales_order_credit_holds_sales_order_id"),
        "sales_order_credit_holds",
        ["sales_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sales_order_credit_holds_tenant_id"),
        "sales_order_credit_holds",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_sales_order_credit_holds_pending",
        "sales_order_credit_holds",
        ["tenant_id", "sales_order_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "intercompany_links",
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("seller_entity_id", sa.Uuid(), nullable=False),
        sa.Column("buyer_entity_id", sa.Uuid(), nullable=False),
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
            "seller_entity_id <> buyer_entity_id", name=op.f("ck_intercompany_links_two_entities")
        ),
        sa.ForeignKeyConstraint(
            ["buyer_entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_intercompany_links_buyer_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_intercompany_links_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_intercompany_links_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["seller_entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_intercompany_links_seller_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_intercompany_links")),
        sa.UniqueConstraint(
            "purchase_order_id", name=op.f("uq_intercompany_links_purchase_order_id")
        ),
        sa.UniqueConstraint("sales_order_id", name=op.f("uq_intercompany_links_sales_order_id")),
    )
    op.create_index(
        op.f("ix_intercompany_links_buyer_entity_id"),
        "intercompany_links",
        ["buyer_entity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_intercompany_links_seller_entity_id"),
        "intercompany_links",
        ["seller_entity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_intercompany_links_tenant_id"), "intercompany_links", ["tenant_id"], unique=False
    )
    op.create_table(
        "party_kyc_documents",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("number", sa.String(length=100), nullable=True),
        sa.Column("issuer", sa.String(length=200), nullable=True),
        sa.Column("issuing_country", sa.String(length=2), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "kind IN ('trade_licence', 'company_registration', 'tax_registration', 'import_export_licence', 'bank_letter', 'beneficial_ownership', 'identity_document', 'address_proof', 'sanctions_declaration', 'credit_report', 'other')",
            name=op.f("ck_party_kyc_documents_kind_valid"),
        ),
        sa.CheckConstraint(
            "expires_on IS NULL OR issued_on IS NULL OR expires_on >= issued_on",
            name=op.f("ck_party_kyc_documents_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_party_kyc_documents_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_kyc_documents_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_kyc_documents")),
    )
    op.create_index(
        "ix_party_kyc_documents_expires_on",
        "party_kyc_documents",
        ["tenant_id", "expires_on"],
        unique=False,
    )
    op.create_index(
        "ix_party_kyc_documents_party",
        "party_kyc_documents",
        ["tenant_id", "party_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_party_kyc_documents_tenant_id"), "party_kyc_documents", ["tenant_id"], unique=False
    )

    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)
    for statement in FUNCTIONS:
        op.execute(statement)

    # Every workspace's default entity, from its company profile.
    _unforced(
        ("legal_entities",),
        """
        INSERT INTO legal_entities (id, tenant_id, code, legal_name, trade_name,
                                    registered_address, country, base_currency, timezone,
                                    fiscal_year_start_month, is_default, version)
        SELECT eximflow_uuid_v7(), t.id, upper(t.country), COALESCE(t.legal_name, t.name),
               t.trade_name, t.registered_address, t.country, t.base_currency, t.timezone,
               t.fiscal_year_start_month, true, 1
        FROM tenants t
        """,
    )

    # Registrations may belong to a location (before the entity trigger reads it).
    op.add_column("company_registrations", sa.Column("location_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_company_registrations_location_id"),
        "company_registrations",
        ["location_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_company_registrations_location_id_locations"),
        "company_registrations",
        "locations",
        ["location_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    for table, parents in SCOPED.items():
        op.add_column(table, sa.Column("entity_id", sa.Uuid(), nullable=True))
        _unforced(
            (table, "legal_entities"),
            # Rows of a workspace whose tenants row is gone (never in production: tenants are
            # tombstoned, not deleted) still get a default entity, so the column can be NOT NULL.
            ORPHAN_DEFAULTS.format(table=table),
            f"UPDATE {table} AS r SET entity_id = le.id FROM legal_entities le "
            "WHERE le.tenant_id = r.tenant_id AND le.is_default",
        )
        op.alter_column(table, "entity_id", nullable=False)
        op.create_index(op.f(f"ix_{table}_entity_id"), table, ["entity_id"], unique=False)
        op.create_foreign_key(
            op.f(f"fk_{table}_entity_id_legal_entities"),
            table,
            "legal_entities",
            ["entity_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        _entity_trigger(table, parents)
    for table, parents in TRIGGER_ONLY.items():
        _entity_trigger(table, parents)

    # One default company bank account per entity and currency.
    op.drop_index(
        "uq_company_bank_accounts_default",
        table_name="company_bank_accounts",
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.create_index(
        "uq_company_bank_accounts_default",
        "company_bank_accounts",
        ["tenant_id", "entity_id", "currency"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )

    # Numbering: an entity's own series beside the workspace's.
    op.add_column("numbering_series", sa.Column("entity_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_numbering_series_entity_id_legal_entities"),
        "numbering_series",
        "legal_entities",
        ["entity_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_numbering_series_tenant_id", "numbering_series", type_="unique")
    op.create_index(
        "uq_numbering_series_workspace_key",
        "numbering_series",
        ["tenant_id", "key"],
        unique=True,
        postgresql_where=sa.text("entity_id IS NULL"),
    )
    op.create_index(
        "uq_numbering_series_entity_key",
        "numbering_series",
        ["tenant_id", "entity_id", "key"],
        unique=True,
        postgresql_where=sa.text("entity_id IS NOT NULL"),
    )

    # Locations on orders.
    for table, columns in (
        ("sales_orders", ("ship_from_location_id", "bill_from_location_id")),
        ("purchase_orders", ("ship_to_location_id",)),
    ):
        for column in columns:
            op.add_column(table, sa.Column(column, sa.Uuid(), nullable=True))
            op.create_foreign_key(
                op.f(f"fk_{table}_{column}_locations"),
                table,
                "locations",
                [column],
                ["id"],
                ondelete="RESTRICT",
            )
    for table in STOCK_LOCATION_FKS:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT fk_{table}_location_id_locations "
            "FOREIGN KEY (location_id) REFERENCES locations (id) ON DELETE RESTRICT NOT VALID"
        )
    for table, columns in LOCATION_REFS.items():
        listed = ", ".join(columns)
        args = ", ".join(f"'{c}'" for c in columns)
        op.execute(
            f"CREATE TRIGGER trg_{table}_location_entity BEFORE INSERT OR UPDATE OF "
            f"{listed}, entity_id ON {table} FOR EACH ROW "
            f"EXECUTE FUNCTION check_location_entity({args})"
        )

    # The merge redirect.
    op.add_column("parties", sa.Column("merged_into_id", sa.Uuid(), nullable=True))
    op.add_column("parties", sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_parties_merged_into_id_parties"),
        "parties",
        "parties",
        ["merged_into_id"],
        ["id"],
        ondelete="SET NULL",
    )

    current = _live_values(*NOTIFICATION_KIND)
    _set_check(*NOTIFICATION_KIND, (*current, *(v for v in ADDED_KINDS if v not in current)))


def downgrade() -> None:
    kinds = ", ".join(f"'{v}'" for v in ADDED_KINDS)
    _unforced(("notifications",), f"DELETE FROM notifications WHERE kind IN ({kinds})")
    _set_check(
        *NOTIFICATION_KIND,
        tuple(v for v in _live_values(*NOTIFICATION_KIND) if v not in ADDED_KINDS),
    )

    op.drop_constraint(op.f("fk_parties_merged_into_id_parties"), "parties", type_="foreignkey")
    op.drop_column("parties", "merged_at")
    op.drop_column("parties", "merged_into_id")

    for table in LOCATION_REFS:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_location_entity ON {table}")
    for table in STOCK_LOCATION_FKS:
        op.execute(
            f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS fk_{table}_location_id_locations"
        )
    for table, column in (
        ("sales_orders", "bill_from_location_id"),
        ("sales_orders", "ship_from_location_id"),
        ("purchase_orders", "ship_to_location_id"),
    ):
        op.drop_column(table, column)

    _unforced(("numbering_series",), "DELETE FROM numbering_series WHERE entity_id IS NOT NULL")
    op.drop_index(
        "uq_numbering_series_entity_key",
        table_name="numbering_series",
        postgresql_where=sa.text("entity_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_numbering_series_workspace_key",
        table_name="numbering_series",
        postgresql_where=sa.text("entity_id IS NULL"),
    )
    op.drop_column("numbering_series", "entity_id")
    op.create_unique_constraint(
        "uq_numbering_series_tenant_id", "numbering_series", ["tenant_id", "key"]
    )

    # Defaults of other entities stop being defaults (one per currency again).
    _unforced(
        ("company_bank_accounts", "legal_entities"),
        "UPDATE company_bank_accounts AS a SET is_default = false FROM legal_entities le "
        "WHERE le.id = a.entity_id AND NOT le.is_default AND a.is_default",
    )
    op.drop_index(
        "uq_company_bank_accounts_default",
        table_name="company_bank_accounts",
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )
    op.create_index(
        "uq_company_bank_accounts_default",
        "company_bank_accounts",
        ["tenant_id", "currency"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )

    for table in (*SCOPED, *TRIGGER_ONLY):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_entity ON {table}")
    for table in SCOPED:
        op.drop_column(table, "entity_id")
    op.drop_column("company_registrations", "location_id")

    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    for name in (
        "check_location_entity()",
        "set_entity_id()",
        "default_legal_entity(uuid)",
        "eximflow_uuid_v7()",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {name}")
