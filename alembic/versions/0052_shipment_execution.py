"""shipment execution (C2): roll-overs, VGM, packing list, transport documents, buyer document rules

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-01

ADRs 0090-0093.
- New tenant tables (forced RLS): `booking_rollovers`, `milestone_revisions`, `vgm_declarations`,
  `packing_lists`, `packing_list_packages`, `transport_documents`, `party_document_requirements`.
- `shipments`: the parties block (forwarder, CHA, freight terms, insurance responsibility).
- `bookings`: why and when a booking was cancelled.
- `containers`: `archived_at` (DELETE archives, ADR 0074); container numbers are unique among the
  shipment's live containers.
- `shipment_doc_requirements`: manual rows (`rules_source = 'manual'`, added to the values the
  live CHECK allows; the downgrade removes only that one), owner, due date, note and
  the buyer's instructions.

Downgrade drops what this revision added. Containers archived meanwhile and manual requirement rows
have no representation before it and are deleted (FORCE RLS lifted for those statements only).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

NEW_TABLES = (
    "party_document_requirements",
    "booking_rollovers",
    "milestone_revisions",
    "transport_documents",
    "packing_lists",
    "vgm_declarations",
    "packing_list_packages",
)

# `shipment_doc_requirements.rules_source`: this revision adds `manual` (ADR 0093).
RULES_SOURCE = ("shipment_doc_requirements", "rules_source")
MANUAL = "manual"

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "party_document_requirements",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("document_type_code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("needed_by_stage", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("originals", sa.Integer(), nullable=True),
        sa.Column("copies", sa.Integer(), nullable=True),
        sa.Column("legalisation", sa.String(length=24), nullable=True),
        sa.Column("wording", sa.Text(), nullable=True),
        sa.Column("labelling", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("conditions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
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
            "document_type_code ~ '^[A-Z][A-Z0-9_]{1,31}$'",
            name=op.f("ck_party_document_requirements_document_type_code_format"),
        ),
        sa.CheckConstraint(
            "legalisation IS NULL OR legalisation IN ('none', 'chamber_of_commerce', 'apostille', 'embassy', 'consulate', 'notary')",
            name=op.f("ck_party_document_requirements_legalisation_valid"),
        ),
        sa.CheckConstraint(
            "level IN ('mandatory', 'conditional')",
            name=op.f("ck_party_document_requirements_level_valid"),
        ),
        sa.CheckConstraint(
            "needed_by_stage IN ('planning', 'booking', 'docs', 'customs', 'at_sea', 'arrived', 'payment')",
            name=op.f("ck_party_document_requirements_needed_by_stage_valid"),
        ),
        sa.CheckConstraint(
            "provider IN ('seller', 'buyer', 'supplier', 'forwarder', 'carrier', 'broker', 'authority', 'inspection_agency', 'insurer', 'bank', 'us')",
            name=op.f("ck_party_document_requirements_provider_valid"),
        ),
        sa.CheckConstraint(
            "copies IS NULL OR copies >= 0",
            name=op.f("ck_party_document_requirements_copies_not_negative"),
        ),
        sa.CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 365",
            name=op.f("ck_party_document_requirements_lead_time_range"),
        ),
        sa.CheckConstraint(
            "originals IS NULL OR originals >= 0",
            name=op.f("ck_party_document_requirements_originals_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_party_document_requirements_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_party_document_requirements")),
    )
    op.create_index(
        op.f("ix_party_document_requirements_party_id"),
        "party_document_requirements",
        ["party_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_party_document_requirements_tenant_id"),
        "party_document_requirements",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_party_document_requirements_live",
        "party_document_requirements",
        ["party_id", "document_type_code"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "booking_rollovers",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("from_vessel_name", sa.String(length=120), nullable=True),
        sa.Column("from_voyage_no", sa.String(length=32), nullable=True),
        sa.Column("from_etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("from_eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("to_vessel_name", sa.String(length=120), nullable=True),
        sa.Column("to_voyage_no", sa.String(length=32), nullable=True),
        sa.Column("to_etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("to_eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cutoffs_before", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cutoffs_after", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("rolled_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["booking_id"],
            ["bookings.id"],
            name=op.f("fk_booking_rollovers_booking_id_bookings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_booking_rollovers_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_booking_rollovers")),
    )
    op.create_index(
        "ix_booking_rollovers_booking",
        "booking_rollovers",
        ["booking_id", "rolled_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_booking_rollovers_shipment_id"), "booking_rollovers", ["shipment_id"], unique=False
    )
    op.create_index(
        op.f("ix_booking_rollovers_tenant_id"), "booking_rollovers", ["tenant_id"], unique=False
    )
    op.create_table(
        "milestone_revisions",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("milestone_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("planned_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("planned_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("revised_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "actor_type IN ('human', 'ai', 'system')",
            name=op.f("ck_milestone_revisions_actor_type_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'email', 'carrier_api', 'ai', 'system')",
            name=op.f("ck_milestone_revisions_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_milestone_revisions_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["milestone_id"],
            ["milestones.id"],
            name=op.f("fk_milestone_revisions_milestone_id_milestones"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_milestone_revisions_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_milestone_revisions")),
    )
    op.create_index(
        "ix_milestone_revisions_milestone",
        "milestone_revisions",
        ["milestone_id", "revised_at", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_milestone_revisions_shipment_id"),
        "milestone_revisions",
        ["shipment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_milestone_revisions_tenant_id"), "milestone_revisions", ["tenant_id"], unique=False
    )
    op.create_table(
        "transport_documents",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=True),
        sa.Column("document_type_code", sa.String(length=8), nullable=False),
        sa.Column("level", sa.String(length=8), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("issuer_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("bl_form", sa.String(length=16), nullable=True),
        sa.Column("originals_count", sa.Integer(), nullable=True),
        sa.Column("copies_count", sa.Integer(), nullable=True),
        sa.Column("freight_terms", sa.String(length=8), nullable=True),
        sa.Column("place_of_issue", sa.String(length=200), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=True),
        sa.Column("on_board_date", sa.Date(), nullable=True),
        sa.Column("draft_document_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("draft_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("draft_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("draft_approved_by", sa.Uuid(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_method", sa.String(length=24), nullable=True),
        sa.Column("release_reference", sa.String(length=100), nullable=True),
        sa.Column("released_to_id", sa.Uuid(), nullable=True),
        sa.Column("amendment_notes", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "bl_form IS NULL OR bl_form IN ('order', 'straight', 'sea_waybill')",
            name=op.f("ck_transport_documents_bl_form_valid"),
        ),
        sa.CheckConstraint(
            "bl_form IS NULL OR document_type_code = 'BL'",
            name=op.f("ck_transport_documents_bl_form_on_bl"),
        ),
        sa.CheckConstraint(
            "document_type_code IN ('BL', 'AWB', 'CMR', 'CIM')",
            name=op.f("ck_transport_documents_document_type_code_valid"),
        ),
        sa.CheckConstraint(
            "freight_terms IS NULL OR freight_terms IN ('prepaid', 'collect')",
            name=op.f("ck_transport_documents_freight_terms_valid"),
        ),
        sa.CheckConstraint(
            "level IN ('master', 'house')", name=op.f("ck_transport_documents_level_valid")
        ),
        sa.CheckConstraint(
            "release_method IS NULL OR release_method IN ('originals_couriered', 'bank_presentation', 'telex_release', 'sea_waybill', 'express_release', 'electronic')",
            name=op.f("ck_transport_documents_release_method_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'released' OR (released_at IS NOT NULL AND release_method IS NOT NULL)",
            name=op.f("ck_transport_documents_released_has_method"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'draft_approved', 'issued', 'released')",
            name=op.f("ck_transport_documents_status_valid"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('issued', 'released') OR issued_at IS NOT NULL",
            name=op.f("ck_transport_documents_issued_has_time"),
        ),
        sa.CheckConstraint(
            "copies_count IS NULL OR copies_count >= 0", name=op.f("ck_transport_documents_copies")
        ),
        sa.CheckConstraint(
            "originals_count IS NULL OR originals_count >= 0",
            name=op.f("ck_transport_documents_originals"),
        ),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            ["bookings.id"],
            name=op.f("fk_transport_documents_booking_id_bookings"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_transport_documents_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["draft_approved_by"],
            ["users.id"],
            name=op.f("fk_transport_documents_draft_approved_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["draft_document_id"],
            ["documents.id"],
            name=op.f("fk_transport_documents_draft_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id"], ["parties.id"], name=op.f("fk_transport_documents_issuer_id_parties")
        ),
        sa.ForeignKeyConstraint(
            ["released_to_id"],
            ["parties.id"],
            name=op.f("fk_transport_documents_released_to_id_parties"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_transport_documents_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transport_documents")),
    )
    op.create_index(
        op.f("ix_transport_documents_shipment_id"),
        "transport_documents",
        ["shipment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_transport_documents_tenant_id"), "transport_documents", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_transport_documents_tenant_number",
        "transport_documents",
        ["tenant_id", "number"],
        unique=False,
    )
    op.create_index(
        "uq_transport_documents_number",
        "transport_documents",
        ["shipment_id", "document_type_code", "number"],
        unique=True,
        postgresql_where=sa.text("number IS NOT NULL"),
    )
    op.create_table(
        "packing_lists",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("shipping_marks", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("total_net_weight_kg", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("total_gross_weight_kg", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("total_volume_m3", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("revision_reason", sa.Text(), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_by", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("generated_document_id", sa.Uuid(), nullable=True),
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
            "status <> 'final' OR finalized_at IS NOT NULL",
            name=op.f("ck_packing_lists_final_has_time"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'final')", name=op.f("ck_packing_lists_status_valid")
        ),
        sa.CheckConstraint(
            "(total_net_weight_kg IS NULL AND total_gross_weight_kg IS NULL AND total_volume_m3 IS NULL) OR override_reason IS NOT NULL",
            name=op.f("ck_packing_lists_override_has_reason"),
        ),
        sa.CheckConstraint("revision >= 0", name=op.f("ck_packing_lists_revision_not_negative")),
        sa.CheckConstraint(
            "total_gross_weight_kg IS NULL OR total_gross_weight_kg >= 0",
            name=op.f("ck_packing_lists_gross_not_negative"),
        ),
        sa.CheckConstraint(
            "total_net_weight_kg IS NULL OR total_net_weight_kg >= 0",
            name=op.f("ck_packing_lists_net_not_negative"),
        ),
        sa.CheckConstraint(
            "total_volume_m3 IS NULL OR total_volume_m3 >= 0",
            name=op.f("ck_packing_lists_volume_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_packing_lists_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["finalized_by"],
            ["users.id"],
            name=op.f("fk_packing_lists_finalized_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["generated_document_id"],
            ["generated_documents.id"],
            name=op.f("fk_packing_lists_generated_document_id_generated_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_packing_lists_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_packing_lists")),
        sa.UniqueConstraint("shipment_id", name=op.f("uq_packing_lists_shipment_id")),
    )
    op.create_index(
        op.f("ix_packing_lists_tenant_id"), "packing_lists", ["tenant_id"], unique=False
    )
    op.create_table(
        "vgm_declarations",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("container_id", sa.Uuid(), nullable=False),
        sa.Column("container_number", sa.String(length=11), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("verified_gross_mass", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("mass_unit", sa.String(length=3), nullable=False),
        sa.Column("tare_mass", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cargo_mass", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("packing_mass", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("max_gross_mass", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weighed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("weighing_place", sa.String(length=200), nullable=True),
        sa.Column("weighing_reference", sa.String(length=100), nullable=True),
        sa.Column("method_approval_reference", sa.String(length=100), nullable=True),
        sa.Column("signatory_name", sa.String(length=200), nullable=False),
        sa.Column("signatory_position", sa.String(length=120), nullable=True),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("doc_number", sa.String(length=64), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("generated_document_id", sa.Uuid(), nullable=True),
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
            "mass_unit IN ('KGM', 'LBR')", name=op.f("ck_vgm_declarations_mass_unit_valid")
        ),
        sa.CheckConstraint(
            "method <> 'method_2' OR (tare_mass IS NOT NULL AND cargo_mass IS NOT NULL)",
            name=op.f("ck_vgm_declarations_method_2_has_parts"),
        ),
        sa.CheckConstraint(
            "method IN ('method_1', 'method_2')", name=op.f("ck_vgm_declarations_method_valid")
        ),
        sa.CheckConstraint(
            "cargo_mass IS NULL OR cargo_mass > 0", name=op.f("ck_vgm_declarations_cargo_positive")
        ),
        sa.CheckConstraint(
            "is_current OR superseded_at IS NOT NULL",
            name=op.f("ck_vgm_declarations_superseded_has_time"),
        ),
        sa.CheckConstraint(
            "max_gross_mass IS NULL OR verified_gross_mass <= max_gross_mass",
            name=op.f("ck_vgm_declarations_within_max_gross"),
        ),
        sa.CheckConstraint(
            "packing_mass IS NULL OR packing_mass >= 0",
            name=op.f("ck_vgm_declarations_packing_not_negative"),
        ),
        sa.CheckConstraint(
            "tare_mass IS NULL OR tare_mass > 0", name=op.f("ck_vgm_declarations_tare_positive")
        ),
        sa.CheckConstraint(
            "verified_gross_mass > 0", name=op.f("ck_vgm_declarations_vgm_positive")
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_vgm_declarations_container_id_containers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_vgm_declarations_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["generated_document_id"],
            ["generated_documents.id"],
            name=op.f("fk_vgm_declarations_generated_document_id_generated_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_vgm_declarations_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vgm_declarations")),
    )
    op.create_index(
        op.f("ix_vgm_declarations_container_id"), "vgm_declarations", ["container_id"], unique=False
    )
    op.create_index(
        op.f("ix_vgm_declarations_shipment_id"), "vgm_declarations", ["shipment_id"], unique=False
    )
    op.create_index(
        op.f("ix_vgm_declarations_tenant_id"), "vgm_declarations", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_vgm_declarations_current",
        "vgm_declarations",
        ["container_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "packing_list_packages",
        sa.Column("packing_list_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=False),
        sa.Column("container_id", sa.Uuid(), nullable=True),
        sa.Column("package_from", sa.Integer(), nullable=False),
        sa.Column("package_to", sa.Integer(), nullable=False),
        sa.Column("package_type", sa.String(length=8), nullable=True),
        sa.Column("marks", sa.Text(), nullable=True),
        sa.Column("batch", sa.String(length=64), nullable=True),
        sa.Column("pallet_no", sa.String(length=32), nullable=True),
        sa.Column("quantity_per_package", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("quantity_unit", sa.String(length=8), nullable=True),
        sa.Column("net_weight_per_package", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("gross_weight_per_package", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weight_unit", sa.String(length=8), nullable=True),
        sa.Column("length", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("width", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("height", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("dimension_unit", sa.String(length=8), nullable=True),
        sa.Column("volume_per_package", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("volume_unit", sa.String(length=8), nullable=True),
        sa.Column("product_packing_id", sa.Uuid(), nullable=True),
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
            "(length IS NULL AND width IS NULL AND height IS NULL) OR (length IS NOT NULL AND width IS NOT NULL AND height IS NOT NULL AND dimension_unit IS NOT NULL)",
            name=op.f("ck_packing_list_packages_dimensions_complete"),
        ),
        sa.CheckConstraint(
            "(net_weight_per_package IS NULL AND gross_weight_per_package IS NULL) OR weight_unit IS NOT NULL",
            name=op.f("ck_packing_list_packages_weight_has_unit"),
        ),
        sa.CheckConstraint(
            "package_from >= 1", name=op.f("ck_packing_list_packages_from_positive")
        ),
        sa.CheckConstraint(
            "package_to >= package_from", name=op.f("ck_packing_list_packages_range_order")
        ),
        sa.CheckConstraint(
            "quantity_per_package IS NULL OR quantity_per_package > 0",
            name=op.f("ck_packing_list_packages_quantity_positive"),
        ),
        sa.CheckConstraint(
            "quantity_per_package IS NULL OR quantity_unit IS NOT NULL",
            name=op.f("ck_packing_list_packages_quantity_has_unit"),
        ),
        sa.CheckConstraint(
            "volume_per_package IS NULL OR length IS NULL",
            name=op.f("ck_packing_list_packages_volume_or_dimensions"),
        ),
        sa.CheckConstraint(
            "volume_per_package IS NULL OR volume_unit IS NOT NULL",
            name=op.f("ck_packing_list_packages_volume_has_unit"),
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_packing_list_packages_container_id_containers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["packing_list_id"],
            ["packing_lists.id"],
            name=op.f("fk_packing_list_packages_packing_list_id_packing_lists"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_packing_list_packages_shipment_line_id_shipment_lines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_packing_id"],
            ["product_packings.id"],
            name=op.f("fk_packing_list_packages_product_packing_id_product_packings"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_packing_list_packages")),
    )
    op.create_index(
        op.f("ix_packing_list_packages_container_id"),
        "packing_list_packages",
        ["container_id"],
        unique=False,
    )
    op.create_index(
        "ix_packing_list_packages_list",
        "packing_list_packages",
        ["packing_list_id", "seq"],
        unique=False,
    )
    op.create_index(
        op.f("ix_packing_list_packages_shipment_line_id"),
        "packing_list_packages",
        ["shipment_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_packing_list_packages_tenant_id"),
        "packing_list_packages",
        ["tenant_id"],
        unique=False,
    )
    op.add_column("bookings", sa.Column("cancel_reason", sa.Text(), nullable=True))
    op.add_column("bookings", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("containers", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "shipment_doc_requirements",
        sa.Column("added_manually", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("shipment_doc_requirements", sa.Column("owner_user_id", sa.Uuid(), nullable=True))
    op.add_column(
        "shipment_doc_requirements", sa.Column("due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("shipment_doc_requirements", sa.Column("note", sa.Text(), nullable=True))
    op.add_column(
        "shipment_doc_requirements",
        sa.Column("buyer_instructions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_shipment_doc_requirements_owner_user_id_users"),
        "shipment_doc_requirements",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("shipments", sa.Column("forwarder_id", sa.Uuid(), nullable=True))
    op.add_column("shipments", sa.Column("cha_id", sa.Uuid(), nullable=True))
    op.add_column("shipments", sa.Column("freight_terms", sa.String(length=8), nullable=True))
    op.add_column(
        "shipments", sa.Column("insurance_responsibility", sa.String(length=8), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_shipments_cha_id_parties"), "shipments", "parties", ["cha_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("fk_shipments_forwarder_id_parties"), "shipments", "parties", ["forwarder_id"], ["id"]
    )
    op.create_check_constraint(
        op.f("ck_shipments_freight_terms_valid"),
        "shipments",
        "freight_terms IS NULL OR freight_terms IN ('prepaid', 'collect')",
    )
    op.create_check_constraint(
        op.f("ck_shipments_insurance_responsibility_valid"),
        "shipments",
        "insurance_responsibility IS NULL OR insurance_responsibility IN ('seller', 'buyer')",
    )
    # Container numbers are unique among the shipment's live containers.
    op.drop_index("uq_containers_number", table_name="containers")
    op.create_index(
        "uq_containers_number",
        "containers",
        ["shipment_id", "container_number"],
        unique=True,
        postgresql_where=sa.text("container_number IS NOT NULL AND archived_at IS NULL"),
    )
    current = _live_values(*RULES_SOURCE)
    if MANUAL not in current:
        _set_values(*RULES_SOURCE, (*current, MANUAL))
    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever other migrations added)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": f"ck_{table}_{column}_valid", "table": table},
        )
        .scalar_one()
    )
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set_values(table: str, column: str, values: Sequence[str]) -> None:
    name = f"ck_{table}_{column}_valid"
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed}))")


def _delete_unforced(table: str, where: str) -> None:
    """Delete rows of every tenant: FORCE ROW LEVEL SECURITY hides them even from the owner, so
    lift it for this one statement (same transaction) and put it back."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {table} WHERE {where}")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_shipments_insurance_responsibility_valid"), "shipments", type_="check"
    )
    op.drop_constraint(op.f("ck_shipments_freight_terms_valid"), "shipments", type_="check")
    op.drop_index(op.f("ix_packing_list_packages_tenant_id"), table_name="packing_list_packages")
    op.drop_index(
        op.f("ix_packing_list_packages_shipment_line_id"), table_name="packing_list_packages"
    )
    op.drop_index("ix_packing_list_packages_list", table_name="packing_list_packages")
    op.drop_index(op.f("ix_packing_list_packages_container_id"), table_name="packing_list_packages")
    op.drop_table("packing_list_packages")
    op.drop_index(
        "uq_vgm_declarations_current",
        table_name="vgm_declarations",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_index(op.f("ix_vgm_declarations_tenant_id"), table_name="vgm_declarations")
    op.drop_index(op.f("ix_vgm_declarations_shipment_id"), table_name="vgm_declarations")
    op.drop_index(op.f("ix_vgm_declarations_container_id"), table_name="vgm_declarations")
    op.drop_table("vgm_declarations")
    op.drop_index(op.f("ix_packing_lists_tenant_id"), table_name="packing_lists")
    op.drop_table("packing_lists")
    op.drop_index(
        "uq_transport_documents_number",
        table_name="transport_documents",
        postgresql_where=sa.text("number IS NOT NULL"),
    )
    op.drop_index("ix_transport_documents_tenant_number", table_name="transport_documents")
    op.drop_index(op.f("ix_transport_documents_tenant_id"), table_name="transport_documents")
    op.drop_index(op.f("ix_transport_documents_shipment_id"), table_name="transport_documents")
    op.drop_table("transport_documents")
    op.drop_index(op.f("ix_milestone_revisions_tenant_id"), table_name="milestone_revisions")
    op.drop_index(op.f("ix_milestone_revisions_shipment_id"), table_name="milestone_revisions")
    op.drop_index("ix_milestone_revisions_milestone", table_name="milestone_revisions")
    op.drop_table("milestone_revisions")
    op.drop_index(op.f("ix_booking_rollovers_tenant_id"), table_name="booking_rollovers")
    op.drop_index(op.f("ix_booking_rollovers_shipment_id"), table_name="booking_rollovers")
    op.drop_index("ix_booking_rollovers_booking", table_name="booking_rollovers")
    op.drop_table("booking_rollovers")
    op.drop_index(
        "uq_party_document_requirements_live",
        table_name="party_document_requirements",
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_party_document_requirements_tenant_id"), table_name="party_document_requirements"
    )
    op.drop_index(
        op.f("ix_party_document_requirements_party_id"), table_name="party_document_requirements"
    )
    op.drop_table("party_document_requirements")
    _delete_unforced("shipment_doc_requirements", f"rules_source = '{MANUAL}'")
    _set_values(*RULES_SOURCE, tuple(v for v in _live_values(*RULES_SOURCE) if v != MANUAL))
    _delete_unforced("containers", "archived_at IS NOT NULL")
    op.drop_index("uq_containers_number", table_name="containers")
    op.create_index(
        "uq_containers_number",
        "containers",
        ["shipment_id", "container_number"],
        unique=True,
        postgresql_where=sa.text("container_number IS NOT NULL"),
    )
    op.drop_constraint(op.f("fk_shipments_forwarder_id_parties"), "shipments", type_="foreignkey")
    op.drop_constraint(op.f("fk_shipments_cha_id_parties"), "shipments", type_="foreignkey")
    op.drop_column("shipments", "insurance_responsibility")
    op.drop_column("shipments", "freight_terms")
    op.drop_column("shipments", "cha_id")
    op.drop_column("shipments", "forwarder_id")
    op.drop_constraint(
        op.f("fk_shipment_doc_requirements_owner_user_id_users"),
        "shipment_doc_requirements",
        type_="foreignkey",
    )
    op.drop_column("shipment_doc_requirements", "buyer_instructions")
    op.drop_column("shipment_doc_requirements", "note")
    op.drop_column("shipment_doc_requirements", "due_at")
    op.drop_column("shipment_doc_requirements", "owner_user_id")
    op.drop_column("shipment_doc_requirements", "added_manually")
    op.drop_column("bookings", "cancelled_at")
    op.drop_column("bookings", "cancel_reason")
    op.drop_column("containers", "archived_at")
