"""shipments: shipments, lines, bookings, containers, contents, milestones, tasks, view
preferences and saved views

Revision ID: 0010
Revises: 0004
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

# Creation order (parents first); dropped in reverse.
TENANT_TABLES = (
    "shipments",
    "shipment_lines",
    "bookings",
    "containers",
    "container_contents",
    "milestones",
    "tasks",
    "view_preferences",
    "saved_views",
)

revision: str = "0010"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "saved_views",
        sa.Column("page", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("layout", sa.String(length=16), nullable=False),
        sa.Column("group_by", sa.String(length=32), nullable=True),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("show_empty", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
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
            "(scope = 'user') = (owner_user_id IS NOT NULL)",
            name=op.f("ck_saved_views_user_scope_has_owner"),
        ),
        sa.CheckConstraint(
            "layout IN ('list', 'board', 'timeline', 'calendar', 'map', 'split')",
            name=op.f("ck_saved_views_layout_valid"),
        ),
        sa.CheckConstraint(
            "page IN ('shipments', 'orders', 'payments', 'parties', 'inbox', 'approvals')",
            name=op.f("ck_saved_views_page_valid"),
        ),
        sa.CheckConstraint("scope IN ('user', 'team')", name=op.f("ck_saved_views_scope_valid")),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_saved_views_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_views")),
    )
    op.create_index(op.f("ix_saved_views_tenant_id"), "saved_views", ["tenant_id"], unique=False)
    op.create_index(
        "ix_saved_views_tenant_page", "saved_views", ["tenant_id", "page"], unique=False
    )
    op.create_table(
        "shipments",
        sa.Column("ref", sa.String(length=40), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("shipper_id", sa.Uuid(), nullable=True),
        sa.Column("consignee_id", sa.Uuid(), nullable=True),
        sa.Column("consignee_text", sa.Text(), nullable=True),
        sa.Column("notify_party_id", sa.Uuid(), nullable=True),
        sa.Column("notify_text", sa.Text(), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("origin_country", sa.String(length=2), nullable=True),
        sa.Column("destination_country", sa.String(length=2), nullable=False),
        sa.Column("place_of_receipt", sa.String(length=200), nullable=True),
        sa.Column("pol", sa.String(length=5), nullable=True),
        sa.Column("pod", sa.String(length=5), nullable=True),
        sa.Column("place_of_delivery", sa.String(length=200), nullable=True),
        sa.Column("incoterm", sa.String(length=3), nullable=False),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("payment_method", sa.String(length=16), nullable=False),
        sa.Column("payment_terms_days", sa.Integer(), nullable=True),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("lc_id", sa.Uuid(), nullable=True),
        sa.Column("packing_material", sa.String(length=16), nullable=True),
        sa.Column("is_fcl", sa.Boolean(), nullable=False),
        sa.Column("stage", sa.String(length=16), nullable=False),
        sa.Column("previous_stage", sa.String(length=16), nullable=True),
        sa.Column("stage_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hold_reason", sa.Text(), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("value_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("value_currency", sa.String(length=3), nullable=True),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("risk_reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("risk_computed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("open_blocking_discrepancies", sa.Integer(), nullable=False),
        sa.Column("payment_overdue", sa.Boolean(), nullable=False),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_shipments_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "mode IN ('sea', 'air', 'road', 'rail', 'multimodal')",
            name=op.f("ck_shipments_mode_valid"),
        ),
        sa.CheckConstraint(
            "packing_material IS NULL OR packing_material IN ('wood_ispm15', 'non_wood', 'mixed', 'bulk', 'unknown')",
            name=op.f("ck_shipments_packing_material_valid"),
        ),
        sa.CheckConstraint(
            "payment_method IN ('advance', 'lc_sight', 'lc_usance', 'cad', 'dp', 'da', 'open_account', 'mixed')",
            name=op.f("ck_shipments_payment_method_valid"),
        ),
        sa.CheckConstraint(
            "pod IS NULL OR pod ~ '^[A-Z]{2}[A-Z2-9]{3}$'", name=op.f("ck_shipments_pod_format")
        ),
        sa.CheckConstraint(
            "pol IS NULL OR pol ~ '^[A-Z]{2}[A-Z2-9]{3}$'", name=op.f("ck_shipments_pol_format")
        ),
        sa.CheckConstraint(
            "previous_stage IS NULL OR previous_stage IN ('planning', 'booking', 'docs', 'customs', 'at_sea', 'arrived', 'payment', 'closed', 'on_hold', 'cancelled')",
            name=op.f("ck_shipments_previous_stage_valid"),
        ),
        sa.CheckConstraint(
            "risk_level IN ('blocking', 'watch', 'on_track')",
            name=op.f("ck_shipments_risk_level_valid"),
        ),
        sa.CheckConstraint(
            "stage <> 'cancelled' OR cancel_reason IS NOT NULL",
            name=op.f("ck_shipments_cancel_reason"),
        ),
        sa.CheckConstraint(
            "stage <> 'on_hold' OR (previous_stage IS NOT NULL AND hold_reason IS NOT NULL)",
            name=op.f("ck_shipments_hold_has_reason"),
        ),
        sa.CheckConstraint(
            "stage IN ('planning', 'booking', 'docs', 'customs', 'at_sea', 'arrived', 'payment', 'closed', 'on_hold', 'cancelled')",
            name=op.f("ck_shipments_stage_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_shipments_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "(value_amount IS NULL) = (value_currency IS NULL)",
            name=op.f("ck_shipments_value_has_currency"),
        ),
        sa.CheckConstraint(
            "open_blocking_discrepancies >= 0", name=op.f("ck_shipments_discrepancies_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["consignee_id"], ["parties.id"], name=op.f("fk_shipments_consignee_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["parties.id"], name=op.f("fk_shipments_customer_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["notify_party_id"], ["parties.id"], name=op.f("fk_shipments_notify_party_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name=op.f("fk_shipments_owner_user_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["shipper_id"], ["parties.id"], name=op.f("fk_shipments_shipper_id_parties")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipments")),
    )
    op.create_index(
        op.f("ix_shipments_sales_order_id"), "shipments", ["sales_order_id"], unique=False
    )
    op.create_index(
        "ix_shipments_tenant_created", "shipments", ["tenant_id", "created_at", "id"], unique=False
    )
    op.create_index(
        "ix_shipments_tenant_customer", "shipments", ["tenant_id", "customer_id"], unique=False
    )
    op.create_index(op.f("ix_shipments_tenant_id"), "shipments", ["tenant_id"], unique=False)
    op.create_index("ix_shipments_tenant_stage", "shipments", ["tenant_id", "stage"], unique=False)
    op.create_index(
        "uq_shipments_tenant_ref_live",
        "shipments",
        ["tenant_id", "ref"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "view_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("page", sa.String(length=32), nullable=False),
        sa.Column("layout", sa.String(length=16), nullable=False),
        sa.Column("group_by", sa.String(length=32), nullable=True),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("show_empty", sa.Boolean(), nullable=False),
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
        sa.CheckConstraint(
            "layout IN ('list', 'board', 'timeline', 'calendar', 'map', 'split')",
            name=op.f("ck_view_preferences_layout_valid"),
        ),
        sa.CheckConstraint(
            "page IN ('shipments', 'orders', 'payments', 'parties', 'inbox', 'approvals')",
            name=op.f("ck_view_preferences_page_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_view_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_view_preferences")),
    )
    op.create_index(
        op.f("ix_view_preferences_tenant_id"), "view_preferences", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_view_preferences_team_page",
        "view_preferences",
        ["tenant_id", "page"],
        unique=True,
        postgresql_where=sa.text("user_id IS NULL"),
    )
    op.create_index(
        "uq_view_preferences_user_page",
        "view_preferences",
        ["tenant_id", "user_id", "page"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_table(
        "bookings",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=True),
        sa.Column("forwarder_id", sa.Uuid(), nullable=True),
        sa.Column("booking_request_ref", sa.String(length=64), nullable=True),
        sa.Column("booking_number", sa.String(length=64), nullable=True),
        sa.Column("service_contract_ref", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("vessel_name", sa.String(length=120), nullable=True),
        sa.Column("vessel_imo", sa.String(length=7), nullable=True),
        sa.Column("voyage_no", sa.String(length=32), nullable=True),
        sa.Column("service_code", sa.String(length=32), nullable=True),
        sa.Column("etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("si_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("vgm_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dg_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cy_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("doc_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column("empty_pickup_depot", sa.String(length=200), nullable=True),
        sa.Column("free_days_origin", sa.Integer(), nullable=True),
        sa.Column("free_days_destination", sa.Integer(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False),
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
            "status IN ('requested', 'received', 'confirmed', 'pending_amendment', 'rejected', 'cancelled', 'completed')",
            name=op.f("ck_bookings_status_valid"),
        ),
        sa.CheckConstraint(
            "carrier_id IS NOT NULL OR forwarder_id IS NOT NULL",
            name=op.f("ck_bookings_has_carrier_or_forwarder"),
        ),
        sa.CheckConstraint(
            "etd IS NULL OR eta IS NULL OR eta >= etd", name=op.f("ck_bookings_eta_after_etd")
        ),
        sa.CheckConstraint(
            "free_days_destination IS NULL OR free_days_destination >= 0",
            name=op.f("ck_bookings_free_days_destination"),
        ),
        sa.CheckConstraint(
            "free_days_origin IS NULL OR free_days_origin >= 0",
            name=op.f("ck_bookings_free_days_origin"),
        ),
        sa.ForeignKeyConstraint(
            ["carrier_id"], ["parties.id"], name=op.f("fk_bookings_carrier_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["forwarder_id"], ["parties.id"], name=op.f("fk_bookings_forwarder_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_bookings_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bookings")),
    )
    op.create_index(op.f("ix_bookings_shipment_id"), "bookings", ["shipment_id"], unique=False)
    op.create_index("ix_bookings_tenant_etd", "bookings", ["tenant_id", "etd"], unique=False)
    op.create_index(op.f("ix_bookings_tenant_id"), "bookings", ["tenant_id"], unique=False)
    op.create_index(
        "uq_bookings_current",
        "bookings",
        ["shipment_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "milestones",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("planned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("location", sa.String(length=5), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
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
            "code IN ('CARGO_READY', 'EMPTY_PICKUP', 'STUFFED', 'SI_SUBMITTED', 'VGM_SUBMITTED', 'DG_SUBMITTED', 'DOCS_SUBMITTED', 'GATE_IN', 'CUSTOMS_CLEARED', 'LOADED', 'SAILED', 'TRANSHIPMENT', 'ARRIVED', 'DISCHARGED', 'IMPORT_CLEARED', 'DELIVERED', 'DOCS_TO_BANK', 'PAYMENT_RECEIVED')",
            name=op.f("ck_milestones_code_valid"),
        ),
        sa.CheckConstraint(
            "location IS NULL OR location ~ '^[A-Z]{2}[A-Z2-9]{3}$'",
            name=op.f("ck_milestones_location_format"),
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'email', 'carrier_api', 'ai', 'system')",
            name=op.f("ck_milestones_source_valid"),
        ),
        sa.CheckConstraint(
            "planned_at IS NOT NULL OR actual_at IS NOT NULL",
            name=op.f("ck_milestones_has_planned_or_actual"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_milestones_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_milestones")),
    )
    op.create_index(op.f("ix_milestones_shipment_id"), "milestones", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_milestones_tenant_id"), "milestones", ["tenant_id"], unique=False)
    op.create_index(
        "uq_milestones_shipment_code", "milestones", ["shipment_id", "code"], unique=True
    )
    op.create_table(
        "shipment_lines",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("sales_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("hs_code", sa.String(length=12), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("quantity_unit", sa.String(length=8), nullable=False),
        sa.Column("packages_count", sa.Integer(), nullable=True),
        sa.Column("package_type", sa.String(length=8), nullable=True),
        sa.Column("net_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("gross_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weight_unit", sa.String(length=8), nullable=True),
        sa.Column("volume", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("volume_unit", sa.String(length=8), nullable=True),
        sa.Column("value_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("value_currency", sa.String(length=3), nullable=True),
        sa.Column("origin_country", sa.String(length=2), nullable=True),
        sa.Column("marks_and_numbers", sa.Text(), nullable=True),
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
            "(net_weight IS NULL AND gross_weight IS NULL) OR weight_unit IS NOT NULL",
            name=op.f("ck_shipment_lines_weight_has_unit"),
        ),
        sa.CheckConstraint(
            "(value_amount IS NULL) = (value_currency IS NULL)",
            name=op.f("ck_shipment_lines_value_has_currency"),
        ),
        sa.CheckConstraint(
            "packages_count IS NULL OR packages_count >= 0",
            name=op.f("ck_shipment_lines_packages_count"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_shipment_lines_quantity_positive")),
        sa.CheckConstraint(
            "volume IS NULL OR volume_unit IS NOT NULL",
            name=op.f("ck_shipment_lines_volume_has_unit"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.id"], name=op.f("fk_shipment_lines_product_id_products")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_lines_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_lines")),
    )
    op.create_index(
        op.f("ix_shipment_lines_shipment_id"), "shipment_lines", ["shipment_id"], unique=False
    )
    op.create_index(
        op.f("ix_shipment_lines_tenant_id"), "shipment_lines", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_shipment_lines_line_no", "shipment_lines", ["shipment_id", "line_no"], unique=True
    )
    op.create_table(
        "tasks",
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("subject_type", sa.String(length=40), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("assignee_type", sa.String(length=16), nullable=False),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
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
        sa.CheckConstraint(
            "assignee_type IN ('human', 'ai', 'system')", name=op.f("ck_tasks_assignee_type_valid")
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'timer', 'ai')", name=op.f("ck_tasks_source_valid")
        ),
        sa.CheckConstraint(
            "status IN ('open', 'in_progress', 'waiting_external', 'blocked', 'done', 'cancelled')",
            name=op.f("ck_tasks_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["assignee_user_id"], ["users.id"], name=op.f("fk_tasks_assignee_user_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_tasks_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
    )
    op.create_index(op.f("ix_tasks_shipment_id"), "tasks", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_tasks_tenant_id"), "tasks", ["tenant_id"], unique=False)
    op.create_index(
        "ix_tasks_tenant_status_due", "tasks", ["tenant_id", "status", "due_at"], unique=False
    )
    op.create_index(
        "uq_tasks_dedupe_key",
        "tasks",
        ["tenant_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )
    op.create_table(
        "containers",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=True),
        sa.Column("container_number", sa.String(length=11), nullable=True),
        sa.Column("size_type", sa.String(length=4), nullable=True),
        sa.Column("seal_numbers", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("tare_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cargo_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("vgm_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weight_unit", sa.String(length=8), nullable=True),
        sa.Column("vgm_method", sa.String(length=16), nullable=True),
        sa.Column("vgm_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_reefer", sa.Boolean(), nullable=False),
        sa.Column("reefer_temp_c", sa.Numeric(precision=5, scale=2), nullable=True),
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
            "container_number IS NULL OR container_number ~ '^[A-Z]{3}[UJZ][0-9]{7}$'",
            name=op.f("ck_containers_container_number_format"),
        ),
        sa.CheckConstraint(
            "size_type IS NULL OR size_type ~ '^[0-9A-Z]{4}$'",
            name=op.f("ck_containers_size_type_format"),
        ),
        sa.CheckConstraint(
            "vgm_method IS NULL OR vgm_method IN ('method_1', 'method_2')",
            name=op.f("ck_containers_vgm_method_valid"),
        ),
        sa.CheckConstraint(
            "(tare_weight IS NULL AND cargo_weight IS NULL AND vgm_weight IS NULL) OR weight_unit IS NOT NULL",
            name=op.f("ck_containers_weight_has_unit"),
        ),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            ["bookings.id"],
            name=op.f("fk_containers_booking_id_bookings"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_containers_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_containers")),
    )
    op.create_index(op.f("ix_containers_shipment_id"), "containers", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_containers_tenant_id"), "containers", ["tenant_id"], unique=False)
    op.create_index(
        "ix_containers_tenant_number", "containers", ["tenant_id", "container_number"], unique=False
    )
    op.create_index(
        "uq_containers_number",
        "containers",
        ["shipment_id", "container_number"],
        unique=True,
        postgresql_where=sa.text("container_number IS NOT NULL"),
    )
    op.create_table(
        "container_contents",
        sa.Column("container_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=False),
        sa.Column("packages_count", sa.Integer(), nullable=False),
        sa.Column("net_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("gross_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weight_unit", sa.String(length=8), nullable=True),
        sa.Column("volume", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("volume_unit", sa.String(length=8), nullable=True),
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
            "(net_weight IS NULL AND gross_weight IS NULL) OR weight_unit IS NOT NULL",
            name=op.f("ck_container_contents_weight_has_unit"),
        ),
        sa.CheckConstraint(
            "packages_count >= 0", name=op.f("ck_container_contents_packages_count")
        ),
        sa.CheckConstraint(
            "volume IS NULL OR volume_unit IS NOT NULL",
            name=op.f("ck_container_contents_volume_has_unit"),
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_container_contents_container_id_containers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_container_contents_shipment_line_id_shipment_lines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_container_contents")),
    )
    op.create_index(
        op.f("ix_container_contents_container_id"),
        "container_contents",
        ["container_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_container_contents_shipment_line_id"),
        "container_contents",
        ["shipment_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_container_contents_tenant_id"), "container_contents", ["tenant_id"], unique=False
    )

    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)
