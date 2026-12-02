"""screening: sanctions lists (global) and screening results (tenant)

Revision ID: 0143
Revises: 0072
Create Date: 2026-12-02

ADRs 0234, 0235.
- Global list data, no tenant: `screening_list_versions`, `screening_list_entries`,
  `screening_list_names`. The app role only reads them; the list writer role
  (`eximflow_screening_lists`, NOLOGIN, provisioned with the other roles) writes them, and the app
  role uses it only after `SET LOCAL ROLE` (member WITH INHERIT FALSE, SET TRUE). The downgrade
  drops the tables and leaves the cluster-wide role alone.
- Tenant results with RLS: `screenings` (one run of one party) and `screening_matches`.
No shared CHECK list changes.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import SCREENING_LISTS_ROLE, reference_table_sql, tenant_rls_sql

revision: str = "0143"
down_revision: str | None = "0072"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LIST_CODES = "'us_csl', 'uk_sl', 'un_sc', 'eu_fsf', 'ca_sema', 'au_dfat', 'ch_seco', 'fake'"
ENTITY_TYPES = "'individual', 'entity', 'vessel', 'aircraft', 'unknown'"
NAME_KINDS = "'primary', 'alias', 'former', 'original_script'"
GLOBAL_TABLES = ("screening_list_versions", "screening_list_entries", "screening_list_names")
TENANT_TABLES = ("screenings", "screening_matches")


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _check(table: str, column: str, values: str, *, nullable: bool = False) -> sa.CheckConstraint:
    expr = f"{column} IN ({values})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{column}_valid"))


def upgrade() -> None:
    # ------------------------------------------------------------------ global list data
    op.create_table(
        "screening_list_versions",
        sa.Column("list_code", sa.String(length=16), nullable=False),
        sa.Column("version_label", sa.String(length=200), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entry_count", sa.Integer(), nullable=False),
        sa.Column("name_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _check("screening_list_versions", "list_code", LIST_CODES),
        _check("screening_list_versions", "status", "'current', 'superseded'"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screening_list_versions")),
    )
    op.create_index(
        "uq_screening_list_versions_current",
        "screening_list_versions",
        ["list_code"],
        unique=True,
        postgresql_where=sa.text("status = 'current'"),
    )
    op.create_index(
        "ix_screening_list_versions_list",
        "screening_list_versions",
        ["list_code", "fetched_at"],
        unique=False,
    )

    op.create_table(
        "screening_list_entries",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("list_code", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.String(length=100), nullable=False),
        sa.Column("entity_type", sa.String(length=16), nullable=False),
        sa.Column("primary_name", sa.String(length=500), nullable=False),
        sa.Column("sub_list", sa.String(length=200), nullable=True),
        sa.Column("programmes", postgresql.ARRAY(sa.String(length=300)), nullable=False),
        sa.Column("countries", postgresql.ARRAY(sa.String(length=100)), nullable=False),
        sa.Column("birth_dates", postgresql.ARRAY(sa.String(length=100)), nullable=False),
        sa.Column("listed_on", sa.Date(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        _check("screening_list_entries", "list_code", LIST_CODES),
        _check("screening_list_entries", "entity_type", ENTITY_TYPES),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["screening_list_versions.id"],
            name=op.f("fk_screening_list_entries_version_id_screening_list_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screening_list_entries")),
        sa.UniqueConstraint(
            "version_id", "source_ref", name=op.f("uq_screening_list_entries_version_id")
        ),
    )
    op.create_index(
        op.f("ix_screening_list_entries_version_id"),
        "screening_list_entries",
        ["version_id"],
        unique=False,
    )

    op.create_table(
        "screening_list_names",
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("strength", sa.String(length=8), nullable=False),
        sa.Column("normalized", sa.String(length=500), nullable=False),
        sa.Column("joined", sa.String(length=500), nullable=False),
        sa.Column("keys", postgresql.ARRAY(sa.String(length=100)), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        _check("screening_list_names", "kind", NAME_KINDS),
        _check("screening_list_names", "strength", "'strong', 'weak'"),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["screening_list_entries.id"],
            name=op.f("fk_screening_list_names_entry_id_screening_list_entries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["screening_list_versions.id"],
            name=op.f("fk_screening_list_names_version_id_screening_list_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screening_list_names")),
    )
    op.create_index(op.f("ix_screening_list_names_entry_id"), "screening_list_names", ["entry_id"])
    op.create_index(
        op.f("ix_screening_list_names_version_id"), "screening_list_names", ["version_id"]
    )
    op.create_index(
        "ix_screening_list_names_keys", "screening_list_names", ["keys"], postgresql_using="gin"
    )
    op.create_index(
        "ix_screening_list_names_normalized_trgm",
        "screening_list_names",
        ["normalized"],
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.create_index("ix_screening_list_names_joined", "screening_list_names", ["joined"])
    # Reference data (ADR 0234 §2): no tenant rows, no RLS. The app role reads them; only the
    # list writer role (cluster-wide, provisioned like the scheduler role) writes them, and the
    # app role uses it only after `SET LOCAL ROLE` in the ingestion transaction.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{SCREENING_LISTS_ROLE}') THEN
                RAISE EXCEPTION 'role {SCREENING_LISTS_ROLE} is missing (see infra/postgres/init.sql)';
            END IF;
        END $$
        """
    )
    for table in GLOBAL_TABLES:
        for stmt in reference_table_sql(table):
            op.execute(stmt)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {SCREENING_LISTS_ROLE}")

    # ------------------------------------------------------------------ tenant results
    op.create_table(
        "screenings",
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("context_type", sa.String(length=32), nullable=True),
        sa.Column("context_id", sa.Uuid(), nullable=True),
        sa.Column("screened_names", postgresql.ARRAY(sa.String(length=500)), nullable=False),
        sa.Column("screened_country", sa.String(length=2), nullable=True),
        sa.Column("name_key", sa.String(length=64), nullable=False),
        sa.Column("lists", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("versions_key", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("match_count", sa.Integer(), nullable=False),
        sa.Column("pending_count", sa.Integer(), nullable=False),
        sa.Column("confirmed_count", sa.Integer(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("screened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("screened_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _check(
            "screenings",
            "trigger",
            "'party_created', 'party_changed', 'party_restored', 'list_update', 'manual', "
            "'order_confirmation', 'document_finalization'",
        ),
        _check("screenings", "status", "'clear', 'potential_match'"),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_screenings_party_id_parties"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screenings")),
    )
    op.create_index(op.f("ix_screenings_tenant_id"), "screenings", ["tenant_id"])
    op.create_index(
        "uq_screenings_latest",
        "screenings",
        ["tenant_id", "party_id"],
        unique=True,
        postgresql_where=sa.text("is_latest"),
    )
    op.create_index(
        "ix_screenings_party_versions", "screenings", ["tenant_id", "party_id", "versions_key"]
    )
    op.create_index("ix_screenings_log", "screenings", ["tenant_id", "screened_at", "id"])

    op.create_table(
        "screening_matches",
        sa.Column("screening_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("list_code", sa.String(length=16), nullable=False),
        sa.Column("list_version_id", sa.Uuid(), nullable=False),
        sa.Column("version_label", sa.String(length=200), nullable=False),
        sa.Column("entry_ref", sa.String(length=100), nullable=False),
        sa.Column("entry_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=16), nullable=False),
        sa.Column("listed_name", sa.String(length=500), nullable=False),
        sa.Column("matched_name", sa.String(length=500), nullable=False),
        sa.Column("matched_name_kind", sa.String(length=16), nullable=False),
        sa.Column("screened_name", sa.String(length=500), nullable=False),
        sa.Column("sub_list", sa.String(length=200), nullable=True),
        sa.Column("programmes", postgresql.ARRAY(sa.String(length=300)), nullable=False),
        sa.Column("countries", postgresql.ARRAY(sa.String(length=100)), nullable=False),
        sa.Column("listed_on", sa.Date(), nullable=True),
        sa.Column("score", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("match_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("authorisation_reference", sa.String(length=200), nullable=True),
        sa.Column("carried_from_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("version", sa.Integer(), nullable=False),
        _check("screening_matches", "list_code", LIST_CODES),
        _check("screening_matches", "entity_type", ENTITY_TYPES),
        _check("screening_matches", "matched_name_kind", NAME_KINDS),
        _check("screening_matches", "match_type", "'exact', 'strong', 'possible'"),
        _check(
            "screening_matches",
            "status",
            "'pending', 'cleared', 'confirmed', 'authorised', 'superseded'",
        ),
        sa.CheckConstraint(
            "status <> 'authorised' OR authorisation_reference IS NOT NULL",
            name=op.f("ck_screening_matches_authorised_has_reference"),
        ),
        sa.ForeignKeyConstraint(
            ["screening_id"],
            ["screenings.id"],
            name=op.f("fk_screening_matches_screening_id_screenings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_screening_matches_party_id_parties"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["list_version_id"],
            ["screening_list_versions.id"],
            name=op.f("fk_screening_matches_list_version_id_screening_list_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["carried_from_id"],
            ["screening_matches.id"],
            name=op.f("fk_screening_matches_carried_from_id_screening_matches"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_screening_matches")),
    )
    op.create_index(op.f("ix_screening_matches_tenant_id"), "screening_matches", ["tenant_id"])
    op.create_index(
        op.f("ix_screening_matches_screening_id"), "screening_matches", ["screening_id"]
    )
    op.create_index(
        "ix_screening_matches_party_status",
        "screening_matches",
        ["tenant_id", "party_id", "status"],
    )
    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    op.drop_table("screening_matches")
    op.drop_table("screenings")
    op.drop_table("screening_list_names")
    op.drop_table("screening_list_entries")
    op.drop_table("screening_list_versions")
