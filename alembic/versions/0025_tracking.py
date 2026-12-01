"""tracking: provider subscriptions, DCSA tracking events, vessel positions, shipment
exceptions, freight quotes and their lines; shipment ETA baseline and tracking delay; tracking
webhook sources; tenant lookup and poll fan-out functions (ADR 0055-0057)

Revision ID: 0025
Revises: 0015
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0025"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order (parents first); dropped in reverse.
TENANT_TABLES = (
    "freight_quotes",
    "shipment_exceptions",
    "vessel_positions",
    "freight_quote_lines",
    "tracking_subscriptions",
    "tracking_events",
)

WEBHOOK_SOURCES_BEFORE = "('composio', 'clerk')"
WEBHOOK_SOURCES_AFTER = "('composio', 'clerk', 'terminal49', 'dcsa', 'fake_tracking')"
TASK_SOURCES_BEFORE = "('manual', 'timer', 'ai')"
TASK_SOURCES_AFTER = "('manual', 'timer', 'ai', 'tracking')"

# Which tenants own a subscription known to a provider by this id (webhooks arrive without a
# tenant). Tenant ids only, never row contents (ADR 0009 §6 pattern). Several tenants can track
# the same bill of lading through one provider account, so this returns a set.
TENANTS_FOR_KEY = """
CREATE FUNCTION tenants_for_tracking_key(p_provider text, p_key text)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM tracking_subscriptions
    WHERE provider = p_provider AND (external_id = p_key OR external_ref = p_key)
      AND status <> 'stopped'
    LIMIT 50
$$
"""

DUE_POLL_TENANTS = """
CREATE FUNCTION due_tracking_poll_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM tracking_subscriptions
    WHERE status IN ('pending', 'awaiting', 'active', 'stopping') AND next_poll_at <= at
    LIMIT max_tenants
$$
"""

FUNCTIONS = (
    "tenants_for_tracking_key(text, text)",
    "due_tracking_poll_tenants(timestamptz, int)",
)


def upgrade() -> None:
    op.create_table(
        "freight_quotes",
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("provider_party_id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.String(length=5), nullable=False),
        sa.Column("destination", sa.String(length=5), nullable=False),
        sa.Column("equipment", sa.String(length=4), nullable=False),
        sa.Column("container_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("carrier_name", sa.String(length=120), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("transit_days", sa.Integer(), nullable=True),
        sa.Column("free_days_origin", sa.Integer(), nullable=True),
        sa.Column("free_days_destination", sa.Integer(), nullable=True),
        sa.Column("per_diem_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("per_diem_currency", sa.String(length=3), nullable=True),
        sa.Column("landed_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("landed_currency", sa.String(length=3), nullable=True),
        sa.Column("pricing_issues", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_message_id", sa.Uuid(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("model", sa.String(length=80), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("request_approval_id", sa.Uuid(), nullable=True),
        sa.Column("booking_approval_id", sa.Uuid(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "destination ~ '^[A-Z]{2}[A-Z2-9]{3}$'",
            name=op.f("ck_freight_quotes_destination_format"),
        ),
        sa.CheckConstraint(
            "equipment ~ '^[0-9A-Z]{4}$'", name=op.f("ck_freight_quotes_equipment_format")
        ),
        sa.CheckConstraint(
            "origin ~ '^[A-Z]{2}[A-Z2-9]{3}$'", name=op.f("ck_freight_quotes_origin_format")
        ),
        sa.CheckConstraint(
            "source <> 'ai' OR (model IS NOT NULL AND prompt_version IS NOT NULL)",
            name=op.f("ck_freight_quotes_ai_provenance"),
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'email', 'ai')", name=op.f("ck_freight_quotes_source_valid")
        ),
        sa.CheckConstraint(
            "status IN ('requested', 'received', 'selected', 'booking_requested', 'rejected')",
            name=op.f("ck_freight_quotes_status_valid"),
        ),
        sa.CheckConstraint(
            "(landed_amount IS NULL) = (landed_currency IS NULL)",
            name=op.f("ck_freight_quotes_landed_currency"),
        ),
        sa.CheckConstraint(
            "(per_diem_amount IS NULL) = (per_diem_currency IS NULL)",
            name=op.f("ck_freight_quotes_per_diem_currency"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_freight_quotes_confidence_range"),
        ),
        sa.CheckConstraint(
            "container_count >= 1", name=op.f("ck_freight_quotes_container_count_positive")
        ),
        sa.CheckConstraint(
            "free_days_destination IS NULL OR free_days_destination >= 0",
            name=op.f("ck_freight_quotes_free_days_destination"),
        ),
        sa.CheckConstraint(
            "free_days_origin IS NULL OR free_days_origin >= 0",
            name=op.f("ck_freight_quotes_free_days_origin"),
        ),
        sa.CheckConstraint(
            "transit_days IS NULL OR transit_days >= 0", name=op.f("ck_freight_quotes_transit_days")
        ),
        sa.ForeignKeyConstraint(
            ["provider_party_id"],
            ["parties.id"],
            name=op.f("fk_freight_quotes_provider_party_id_parties"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_freight_quotes_shipment_id_shipments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_freight_quotes")),
    )
    op.create_index(
        "ix_freight_quotes_lane",
        "freight_quotes",
        ["tenant_id", "origin", "destination", "equipment"],
        unique=False,
    )
    op.create_index("ix_freight_quotes_shipment", "freight_quotes", ["shipment_id"], unique=False)
    op.create_index(
        "ix_freight_quotes_tenant_created",
        "freight_quotes",
        ["tenant_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_freight_quotes_tenant_id"), "freight_quotes", ["tenant_id"], unique=False
    )
    op.create_table(
        "shipment_exceptions",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=False),
        sa.Column("facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("wording_ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("chosen_option", sa.String(length=32), nullable=True),
        sa.Column("chosen_by", sa.Uuid(), nullable=True),
        sa.Column("chosen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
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
            "kind IN ('rolled_container', 'missed_cutoff', 'transshipment_delay', 'eta_slip')",
            name=op.f("ck_shipment_exceptions_kind_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'resolved' OR chosen_option IS NOT NULL",
            name=op.f("ck_shipment_exceptions_resolved_has_choice"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'dismissed')",
            name=op.f("ck_shipment_exceptions_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_exceptions_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_exceptions")),
    )
    op.create_index(
        "ix_shipment_exceptions_shipment",
        "shipment_exceptions",
        ["shipment_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_shipment_exceptions_tenant_id"), "shipment_exceptions", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_shipment_exceptions_dedupe",
        "shipment_exceptions",
        ["tenant_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )
    op.create_table(
        "vessel_positions",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("vessel_key", sa.String(length=120), nullable=False),
        sa.Column("vessel_name", sa.String(length=120), nullable=True),
        sa.Column("vessel_imo", sa.String(length=7), nullable=True),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("speed_knots", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("heading_degrees", sa.Integer(), nullable=True),
        sa.Column("position_at", sa.DateTime(timezone=True), nullable=False),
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
            "provider IN ('terminal49', 'dcsa', 'fake')",
            name=op.f("ck_vessel_positions_provider_valid"),
        ),
        sa.CheckConstraint(
            "latitude BETWEEN -90 AND 90", name=op.f("ck_vessel_positions_latitude_range")
        ),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name=op.f("ck_vessel_positions_longitude_range")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_vessel_positions_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vessel_positions")),
    )
    op.create_index(
        "ix_vessel_positions_shipment_at",
        "vessel_positions",
        ["shipment_id", "position_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_vessel_positions_tenant_id"), "vessel_positions", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_vessel_positions_point",
        "vessel_positions",
        ["shipment_id", "vessel_key", "position_at"],
        unique=True,
    )
    op.create_table(
        "freight_quote_lines",
        sa.Column("quote_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("charge_code", sa.String(length=8), nullable=False),
        sa.Column("side", sa.String(length=12), nullable=False),
        sa.Column("basis", sa.String(length=16), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=True),
        sa.Column("unit_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("evidence", sa.String(length=500), nullable=True),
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
            "basis IN ('per_container', 'per_bl', 'per_shipment')",
            name=op.f("ck_freight_quote_lines_basis_valid"),
        ),
        sa.CheckConstraint(
            "charge_code IN ('OCEAN', 'BAF', 'CAF', 'PSS', 'GRI', 'LSS', 'EBS', 'WRS', 'ETS', 'THC', 'DOC', 'SEAL', 'ISPS', 'DO', 'CUSTOMS', 'OTHER')",
            name=op.f("ck_freight_quote_lines_charge_code_valid"),
        ),
        sa.CheckConstraint(
            "side IN ('freight', 'origin', 'destination')",
            name=op.f("ck_freight_quote_lines_side_valid"),
        ),
        sa.CheckConstraint("quantity >= 1", name=op.f("ck_freight_quote_lines_quantity_positive")),
        sa.CheckConstraint(
            "unit_amount >= 0", name=op.f("ck_freight_quote_lines_unit_amount_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["quote_id"],
            ["freight_quotes.id"],
            name=op.f("fk_freight_quote_lines_quote_id_freight_quotes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_freight_quote_lines")),
    )
    op.create_index(
        "ix_freight_quote_lines_quote", "freight_quote_lines", ["quote_id", "line_no"], unique=True
    )
    op.create_index(
        op.f("ix_freight_quote_lines_tenant_id"), "freight_quote_lines", ["tenant_id"], unique=False
    )
    op.create_table(
        "tracking_subscriptions",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("container_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("ref_type", sa.String(length=16), nullable=False),
        sa.Column("ref_value", sa.String(length=64), nullable=False),
        sa.Column("carrier_scac", sa.String(length=4), nullable=True),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("external_ref", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("failure_reason", sa.String(length=300), nullable=True),
        sa.Column("next_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_webhook_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("poll_failures", sa.Integer(), nullable=False),
        sa.Column("last_free_days", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "carrier_scac IS NULL OR carrier_scac ~ '^[A-Z]{2,4}$'",
            name=op.f("ck_tracking_subscriptions_carrier_scac_format"),
        ),
        sa.CheckConstraint(
            "provider IN ('terminal49', 'dcsa', 'fake')",
            name=op.f("ck_tracking_subscriptions_provider_valid"),
        ),
        sa.CheckConstraint(
            "ref_type IN ('container', 'booking', 'bill_of_lading')",
            name=op.f("ck_tracking_subscriptions_ref_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'awaiting', 'active', 'failed', 'stopping', 'stopped')",
            name=op.f("ck_tracking_subscriptions_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_tracking_subscriptions_container_id_containers"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_tracking_subscriptions_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracking_subscriptions")),
    )
    op.create_index(
        "ix_tracking_subscriptions_external",
        "tracking_subscriptions",
        ["provider", "external_id"],
        unique=False,
    )
    op.create_index(
        "ix_tracking_subscriptions_external_ref",
        "tracking_subscriptions",
        ["provider", "external_ref"],
        unique=False,
    )
    op.create_index(
        "ix_tracking_subscriptions_poll",
        "tracking_subscriptions",
        ["status", "next_poll_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tracking_subscriptions_shipment_id"),
        "tracking_subscriptions",
        ["shipment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tracking_subscriptions_tenant_id"),
        "tracking_subscriptions",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_tracking_subscriptions_ref",
        "tracking_subscriptions",
        ["shipment_id", "provider", "ref_type", "ref_value"],
        unique=True,
    )
    op.create_table(
        "tracking_events",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("container_id", sa.Uuid(), nullable=True),
        sa.Column("container_number", sa.String(length=11), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("event_code", sa.String(length=4), nullable=False),
        sa.Column("classifier", sa.String(length=3), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("location_unlocode", sa.String(length=5), nullable=True),
        sa.Column("location_name", sa.String(length=200), nullable=True),
        sa.Column("location_role", sa.String(length=16), nullable=False),
        sa.Column("vessel_name", sa.String(length=120), nullable=True),
        sa.Column("vessel_imo", sa.String(length=7), nullable=True),
        sa.Column("voyage_no", sa.String(length=32), nullable=True),
        sa.Column("empty_indicator", sa.String(length=5), nullable=True),
        sa.Column("source_event", sa.String(length=120), nullable=True),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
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
            "classifier IN ('PLN', 'EST', 'ACT')", name=op.f("ck_tracking_events_classifier_valid")
        ),
        sa.CheckConstraint(
            "empty_indicator IS NULL OR empty_indicator IN ('LADEN', 'EMPTY')",
            name=op.f("ck_tracking_events_empty_indicator_valid"),
        ),
        sa.CheckConstraint(
            "event_code ~ '^[A-Z]{4}$'", name=op.f("ck_tracking_events_event_code_format")
        ),
        sa.CheckConstraint(
            "event_type IN ('transport', 'equipment', 'shipment')",
            name=op.f("ck_tracking_events_event_type_valid"),
        ),
        sa.CheckConstraint(
            "location_role IN ('origin', 'transshipment', 'destination', 'inland', 'unknown')",
            name=op.f("ck_tracking_events_location_role_valid"),
        ),
        sa.CheckConstraint(
            "location_unlocode IS NULL OR location_unlocode ~ '^[A-Z]{2}[A-Z2-9]{3}$'",
            name=op.f("ck_tracking_events_location_unlocode_format"),
        ),
        sa.CheckConstraint(
            "provider IN ('terminal49', 'dcsa', 'fake')",
            name=op.f("ck_tracking_events_provider_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_tracking_events_container_id_containers"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_tracking_events_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["tracking_subscriptions.id"],
            name=op.f("fk_tracking_events_subscription_id_tracking_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracking_events")),
    )
    op.create_index(
        "ix_tracking_events_shipment_at",
        "tracking_events",
        ["shipment_id", "event_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tracking_events_subscription_id"),
        "tracking_events",
        ["subscription_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tracking_events_tenant_id"), "tracking_events", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_tracking_events_provider_event",
        "tracking_events",
        ["tenant_id", "shipment_id", "provider", "provider_event_id"],
        unique=True,
    )

    op.add_column("shipments", sa.Column("baseline_eta", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "shipments",
        sa.Column(
            "tracking_delay_hours", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
    )
    op.create_check_constraint(
        "tracking_delay_not_negative", "shipments", "tracking_delay_hours >= 0"
    )
    op.execute("ALTER TABLE tasks DROP CONSTRAINT ck_tasks_source_valid")
    op.execute(
        f"ALTER TABLE tasks ADD CONSTRAINT ck_tasks_source_valid CHECK (source IN {TASK_SOURCES_AFTER})"
    )
    op.execute("ALTER TABLE webhook_events DROP CONSTRAINT ck_webhook_events_source_valid")
    op.execute(
        "ALTER TABLE webhook_events ADD CONSTRAINT ck_webhook_events_source_valid"
        f" CHECK (source IN {WEBHOOK_SOURCES_AFTER})"
    )

    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    op.execute(f"GRANT SELECT ON tracking_subscriptions TO {SCHEDULER_ROLE}")
    op.execute(TENANTS_FOR_KEY)
    op.execute(DUE_POLL_TENANTS)
    # The owner needs CREATE on the schema while ownership moves (see app.db.rls).
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    for fn in FUNCTIONS:
        op.execute(f"ALTER FUNCTION {fn} OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    for fn in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {APP_ROLE}")


def downgrade() -> None:
    for fn in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    op.execute(f"REVOKE SELECT ON tracking_subscriptions FROM {SCHEDULER_ROLE}")
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)
    op.execute("DELETE FROM webhook_events WHERE source IN ('terminal49', 'dcsa', 'fake_tracking')")
    op.execute("ALTER TABLE webhook_events DROP CONSTRAINT ck_webhook_events_source_valid")
    op.execute(
        "ALTER TABLE webhook_events ADD CONSTRAINT ck_webhook_events_source_valid"
        f" CHECK (source IN {WEBHOOK_SOURCES_BEFORE})"
    )
    # The owner is subject to forced RLS too: lift it for this one cross-tenant data fix.
    op.execute("ALTER TABLE tasks NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE tasks SET source = 'timer' WHERE source = 'tracking'")
    op.execute("ALTER TABLE tasks FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tasks DROP CONSTRAINT ck_tasks_source_valid")
    op.execute(
        f"ALTER TABLE tasks ADD CONSTRAINT ck_tasks_source_valid CHECK (source IN {TASK_SOURCES_BEFORE})"
    )
    op.drop_constraint("tracking_delay_not_negative", "shipments", type_="check")
    op.drop_column("shipments", "tracking_delay_hours")
    op.drop_column("shipments", "baseline_eta")
