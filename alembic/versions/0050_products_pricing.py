"""products and pricing: classifications, units, packings, price lists, national tariff lines

Revision ID: 0050
Revises: 0056
Create Date: 2026-12-01

ADRs 0082-0084.
- `products`: customs description, technical name, CAS number, grade, `variant_of_id`.
- New tenant tables (forced RLS): `product_classifications`, `product_units`, `product_packings`,
  `price_lists`, `price_list_buyers`, `price_list_lines`, `price_list_breaks`.
- New global reference table `tariff_lines` (app role SELECT only; rows come from
  `python -m app.seed reference`).
- Record subjects gain `price_list` (comments, file links, interactions) and list exports gain
  `price_lists`. The CHECKs are rebuilt from the live constraint plus the new value, so a parallel
  branch adding another value in its own migration keeps it whichever runs first.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import reference_table_sql, tenant_rls_sql

revision: str = "0050"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "product_classifications",
    "product_units",
    "product_packings",
    "price_lists",
    "price_list_buyers",
    "price_list_lines",
    "price_list_breaks",
)
SUBJECT = "price_list"
SUBJECT_TABLES = ("comments", "file_links", "interactions")
EXPORT_RESOURCE = "price_lists"
INCOTERMS = "'EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP'"


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _audit() -> list[sa.Column[object]]:
    return [
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def _tenant_index(table: str) -> None:
    op.create_index(op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False)


def upgrade() -> None:
    # ------------------------------------------------------------------ products
    op.add_column("products", sa.Column("customs_description", sa.Text(), nullable=True))
    op.add_column("products", sa.Column("technical_name", sa.String(length=300), nullable=True))
    op.add_column("products", sa.Column("cas_number", sa.String(length=12), nullable=True))
    op.add_column("products", sa.Column("grade", sa.String(length=100), nullable=True))
    op.add_column("products", sa.Column("variant_of_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_products_variant_of_id_products"),
        "products",
        "products",
        ["variant_of_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_products_variant_of_id"), "products", ["variant_of_id"], unique=False)
    op.create_check_constraint(
        op.f("ck_products_cas_number_format"),
        "products",
        "cas_number IS NULL OR cas_number ~ '^[0-9]{2,7}-[0-9]{2}-[0-9]$'",
    )
    op.create_check_constraint(
        op.f("ck_products_variant_not_self"),
        "products",
        "variant_of_id IS NULL OR variant_of_id <> id",
    )

    # ------------------------------------------------------------------ classifications
    op.create_table(
        "product_classifications",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("export_code", sa.String(length=12), nullable=True),
        sa.Column("import_code", sa.String(length=12), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        *_audit(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "country ~ '^[A-Z]{2}$'", name=op.f("ck_product_classifications_country_format")
        ),
        sa.CheckConstraint(
            "export_code IS NULL OR export_code ~ '^[0-9]{4,12}$'",
            name=op.f("ck_product_classifications_export_code_format"),
        ),
        sa.CheckConstraint(
            "import_code IS NULL OR import_code ~ '^[0-9]{4,12}$'",
            name=op.f("ck_product_classifications_import_code_format"),
        ),
        sa.CheckConstraint(
            "export_code IS NOT NULL OR import_code IS NOT NULL",
            name=op.f("ck_product_classifications_has_a_code"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_classifications_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_classifications")),
        sa.UniqueConstraint("product_id", "country", name="uq_product_classifications_country"),
    )
    _tenant_index("product_classifications")
    op.create_index(
        op.f("ix_product_classifications_product_id"),
        "product_classifications",
        ["product_id"],
        unique=False,
    )

    # ------------------------------------------------------------------ units
    op.create_table(
        "product_units",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("factor", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        *_audit(),
        sa.CheckConstraint("factor > 0", name=op.f("ck_product_units_factor_positive")),
        sa.CheckConstraint("position >= 0", name=op.f("ck_product_units_position_non_negative")),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_units_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_units")),
        sa.UniqueConstraint("product_id", "unit", name="uq_product_units_unit"),
    )
    _tenant_index("product_units")
    op.create_index(
        op.f("ix_product_units_product_id"), "product_units", ["product_id"], unique=False
    )

    # ------------------------------------------------------------------ packings
    op.create_table(
        "product_packings",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("package_type", sa.String(length=2), nullable=False),
        sa.Column("quantity_per_package", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("quantity_unit", sa.String(length=8), nullable=False),
        sa.Column("inner_package_type", sa.String(length=2), nullable=True),
        sa.Column("inner_count", sa.Integer(), nullable=True),
        sa.Column("net_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("tare_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("gross_weight", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("weight_unit", sa.String(length=8), nullable=True),
        sa.Column("length", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("width", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("height", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("dimension_unit", sa.String(length=8), nullable=True),
        sa.Column("volume_cbm", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("packages_per_pallet", sa.Integer(), nullable=True),
        sa.Column("container_fill", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        *_audit(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "package_type ~ '^[A-Z0-9]{2}$'", name=op.f("ck_product_packings_package_type_format")
        ),
        sa.CheckConstraint(
            "inner_package_type IS NULL OR inner_package_type ~ '^[A-Z0-9]{2}$'",
            name=op.f("ck_product_packings_inner_package_type_format"),
        ),
        sa.CheckConstraint(
            "quantity_per_package > 0", name=op.f("ck_product_packings_quantity_positive")
        ),
        sa.CheckConstraint(
            "(inner_package_type IS NULL) = (inner_count IS NULL)",
            name=op.f("ck_product_packings_inner_complete"),
        ),
        sa.CheckConstraint(
            "inner_count IS NULL OR inner_count > 0",
            name=op.f("ck_product_packings_inner_count_positive"),
        ),
        sa.CheckConstraint(
            "(net_weight IS NULL AND tare_weight IS NULL AND gross_weight IS NULL)"
            " = (weight_unit IS NULL)",
            name=op.f("ck_product_packings_weights_have_unit"),
        ),
        sa.CheckConstraint(
            "(net_weight IS NULL OR net_weight > 0) AND (tare_weight IS NULL OR tare_weight >= 0)"
            " AND (gross_weight IS NULL OR gross_weight > 0)",
            name=op.f("ck_product_packings_weights_valid"),
        ),
        sa.CheckConstraint(
            "(length IS NULL) = (width IS NULL) AND (width IS NULL) = (height IS NULL)"
            " AND (height IS NULL) = (dimension_unit IS NULL)"
            " AND (height IS NULL) = (volume_cbm IS NULL)",
            name=op.f("ck_product_packings_dimensions_complete"),
        ),
        sa.CheckConstraint(
            "length IS NULL OR (length > 0 AND width > 0 AND height > 0)",
            name=op.f("ck_product_packings_dimensions_positive"),
        ),
        sa.CheckConstraint(
            "packages_per_pallet IS NULL OR packages_per_pallet > 0",
            name=op.f("ck_product_packings_per_pallet_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_packings_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_packings")),
    )
    _tenant_index("product_packings")
    op.create_index(
        op.f("ix_product_packings_product_id"), "product_packings", ["product_id"], unique=False
    )
    op.create_index(
        "uq_product_packings_default",
        "product_packings",
        ["tenant_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND archived_at IS NULL"),
    )

    # ------------------------------------------------------------------ price lists
    op.create_table(
        "price_lists",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("countries", postgresql.ARRAY(sa.String(length=2)), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("cloned_from_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        *_audit(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'inactive')", name=op.f("ck_price_lists_status_valid")
        ),
        sa.CheckConstraint(
            f"incoterm IS NULL OR incoterm IN ({INCOTERMS})",
            name=op.f("ck_price_lists_incoterm_valid"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_price_lists_currency_format")),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name=op.f("ck_price_lists_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["cloned_from_id"],
            ["price_lists.id"],
            name=op.f("fk_price_lists_cloned_from_id_price_lists"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_lists")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_price_lists_tenant_ref"),
    )
    _tenant_index("price_lists")
    op.create_index("ix_price_lists_status", "price_lists", ["tenant_id", "status"], unique=False)
    op.create_index(
        "ix_price_lists_ref_trgm",
        "price_lists",
        ["ref"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_price_lists_name_trgm",
        "price_lists",
        ["name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )

    op.create_table(
        "price_list_buyers",
        sa.Column("price_list_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_price_list_buyers_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["price_list_id"],
            ["price_lists.id"],
            name=op.f("fk_price_list_buyers_price_list_id_price_lists"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_list_buyers")),
        sa.UniqueConstraint("price_list_id", "party_id", name="uq_price_list_buyers_party"),
    )
    _tenant_index("price_list_buyers")
    op.create_index(
        op.f("ix_price_list_buyers_party_id"), "price_list_buyers", ["party_id"], unique=False
    )
    op.create_index(
        op.f("ix_price_list_buyers_price_list_id"),
        "price_list_buyers",
        ["price_list_id"],
        unique=False,
    )

    op.create_table(
        "price_list_lines",
        sa.Column("price_list_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("packing_id", sa.Uuid(), nullable=True),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("moq", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "unit_price >= 0", name=op.f("ck_price_list_lines_unit_price_non_negative")
        ),
        sa.CheckConstraint("moq IS NULL OR moq > 0", name=op.f("ck_price_list_lines_moq_positive")),
        sa.CheckConstraint("position >= 0", name=op.f("ck_price_list_lines_position_non_negative")),
        sa.ForeignKeyConstraint(
            ["packing_id"],
            ["product_packings.id"],
            name=op.f("fk_price_list_lines_packing_id_product_packings"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["price_list_id"],
            ["price_lists.id"],
            name=op.f("fk_price_list_lines_price_list_id_price_lists"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_price_list_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_list_lines")),
        sa.UniqueConstraint(
            "price_list_id",
            "product_id",
            "packing_id",
            "unit",
            name="uq_price_list_lines_item",
            postgresql_nulls_not_distinct=True,
        ),
    )
    _tenant_index("price_list_lines")
    for column in ("price_list_id", "product_id", "packing_id"):
        op.create_index(
            op.f(f"ix_price_list_lines_{column}"), "price_list_lines", [column], unique=False
        )

    op.create_table(
        "price_list_breaks",
        sa.Column("line_id", sa.Uuid(), nullable=False),
        sa.Column("min_quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "min_quantity > 0", name=op.f("ck_price_list_breaks_min_quantity_positive")
        ),
        sa.CheckConstraint(
            "unit_price >= 0", name=op.f("ck_price_list_breaks_unit_price_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["price_list_lines.id"],
            name=op.f("fk_price_list_breaks_line_id_price_list_lines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_list_breaks")),
        sa.UniqueConstraint("line_id", "min_quantity", name="uq_price_list_breaks_quantity"),
    )
    _tenant_index("price_list_breaks")
    op.create_index(
        op.f("ix_price_list_breaks_line_id"), "price_list_breaks", ["line_id"], unique=False
    )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ------------------------------------------------------------------ tariff lines (reference)
    op.create_table(
        "tariff_lines",
        sa.Column("country", sa.CHAR(length=2), nullable=False),
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("schedule", sa.Text(), nullable=False),
        sa.Column("hs6", sa.CHAR(length=6), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(length=3), nullable=True),
        sa.Column("edition", sa.Text(), nullable=False),
        sa.CheckConstraint("code ~ '^[0-9]{6,12}$'", name=op.f("ck_tariff_lines_code_format")),
        sa.CheckConstraint("hs6 = left(code, 6)", name=op.f("ck_tariff_lines_hs6_prefix")),
        sa.ForeignKeyConstraint(
            ["country"], ["countries.iso2"], name=op.f("fk_tariff_lines_country_countries")
        ),
        sa.ForeignKeyConstraint(["unit"], ["units.code"], name=op.f("fk_tariff_lines_unit_units")),
        sa.PrimaryKeyConstraint("country", "code", name=op.f("pk_tariff_lines")),
    )
    op.create_index("ix_tariff_lines_country_hs6", "tariff_lines", ["country", "hs6"], unique=False)
    op.create_index(
        "ix_tariff_lines_description_trgm",
        "tariff_lines",
        ["description"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"description": "gin_trgm_ops"},
    )
    for stmt in reference_table_sql("tariff_lines"):
        op.execute(stmt)

    # ------------------------------------------------------------------ record subjects
    for table in SUBJECT_TABLES:
        values = _subject_values(table)
        if SUBJECT not in values:
            _subject_check(table, [*values, SUBJECT])
    resources = _allowed("exports", "ck_exports_resource_valid")
    if EXPORT_RESOURCE not in resources:
        _check("exports", "ck_exports_resource_valid", "resource", [*resources, EXPORT_RESOURCE])


def _allowed(table: str, name: str) -> list[str]:
    """The values a live `IN (...)` CHECK allows, in order."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = CAST(:table AS regclass) AND conname = :name"
            ),
            {"table": table, "name": name},
        )
        .scalar_one()
    )
    return re.findall(r"'([a-z_]+)'", str(definition))


def _check(table: str, name: str, column: str, values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed}))")


def _subject_values(table: str) -> list[str]:
    """The values the live `subject_type` CHECK of `table` allows, in order."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = CAST(:table AS regclass) AND conname = :name"
            ),
            {"table": table, "name": f"ck_{table}_subject_type_valid"},
        )
        .scalar_one()
    )
    return re.findall(r"'([a-z_]+)'", str(definition))


def _subject_check(table: str, values: list[str]) -> None:
    name = f"ck_{table}_subject_type_valid"
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK (subject_type IN ({allowed}))")


def _delete_unforced(table: str, where: str) -> None:
    """Delete rows of every tenant: FORCE ROW LEVEL SECURITY hides them even from the owner, so
    lift it for this one statement (same transaction) and put it back."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {table} WHERE {where}")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    _delete_unforced("exports", f"resource = '{EXPORT_RESOURCE}'")
    _check(
        "exports",
        "ck_exports_resource_valid",
        "resource",
        [v for v in _allowed("exports", "ck_exports_resource_valid") if v != EXPORT_RESOURCE],
    )
    # What was recorded about price lists goes with them.
    for table in SUBJECT_TABLES:
        _delete_unforced(table, f"subject_type = '{SUBJECT}'")
        _subject_check(table, [v for v in _subject_values(table) if v != SUBJECT])
    _delete_unforced("tasks", f"record_type = '{SUBJECT}'")

    op.drop_index("ix_tariff_lines_description_trgm", table_name="tariff_lines")
    op.drop_index("ix_tariff_lines_country_hs6", table_name="tariff_lines")
    op.drop_table("tariff_lines")

    op.drop_index(op.f("ix_price_list_breaks_line_id"), table_name="price_list_breaks")
    op.drop_index(op.f("ix_price_list_breaks_tenant_id"), table_name="price_list_breaks")
    op.drop_table("price_list_breaks")
    for column in ("packing_id", "product_id", "price_list_id", "tenant_id"):
        op.drop_index(op.f(f"ix_price_list_lines_{column}"), table_name="price_list_lines")
    op.drop_table("price_list_lines")
    for column in ("price_list_id", "party_id", "tenant_id"):
        op.drop_index(op.f(f"ix_price_list_buyers_{column}"), table_name="price_list_buyers")
    op.drop_table("price_list_buyers")
    op.drop_index("ix_price_lists_name_trgm", table_name="price_lists")
    op.drop_index("ix_price_lists_ref_trgm", table_name="price_lists")
    op.drop_index("ix_price_lists_status", table_name="price_lists")
    op.drop_index(op.f("ix_price_lists_tenant_id"), table_name="price_lists")
    op.drop_table("price_lists")

    op.drop_index("uq_product_packings_default", table_name="product_packings")
    op.drop_index(op.f("ix_product_packings_product_id"), table_name="product_packings")
    op.drop_index(op.f("ix_product_packings_tenant_id"), table_name="product_packings")
    op.drop_table("product_packings")
    op.drop_index(op.f("ix_product_units_product_id"), table_name="product_units")
    op.drop_index(op.f("ix_product_units_tenant_id"), table_name="product_units")
    op.drop_table("product_units")
    op.drop_index(
        op.f("ix_product_classifications_product_id"), table_name="product_classifications"
    )
    op.drop_index(
        op.f("ix_product_classifications_tenant_id"), table_name="product_classifications"
    )
    op.drop_table("product_classifications")

    op.drop_constraint(op.f("ck_products_variant_not_self"), "products", type_="check")
    op.drop_constraint(op.f("ck_products_cas_number_format"), "products", type_="check")
    op.drop_index(op.f("ix_products_variant_of_id"), table_name="products")
    op.drop_constraint(op.f("fk_products_variant_of_id_products"), "products", type_="foreignkey")
    for column in ("variant_of_id", "grade", "cas_number", "technical_name", "customs_description"):
        op.drop_column("products", column)
