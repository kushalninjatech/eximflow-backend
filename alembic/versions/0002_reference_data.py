"""reference data: global (non-tenant) countries, currencies, ports, Incoterms, units, packages,
container types, IMDG classes and the HS 2022 structure

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01

Rows are loaded by `python -m app.seed reference` (idempotent upsert, owner role), not here.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import reference_table_sql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the value sets in app/core/reference_constants.py at this revision.
_COORD_SOURCES = "'unlocode', 'geonames', 'eximflow'"
_SCOPES = "'any', 'sea_only'"
_PLACE_TYPES = (
    "'place_of_delivery', 'place_of_destination', 'port_of_shipment', 'port_of_destination'"
)
_UNIT_KINDS = "'weight', 'volume', 'length', 'area', 'count', 'packaging'"
_CONTAINER_GROUPS = "'general', 'reefer', 'open_top', 'flat_rack', 'tank', 'ventilated', 'bulk'"

TABLES = (
    "currencies",
    "countries",
    "ports",
    "incoterms",
    "units",
    "package_types",
    "container_types",
    "imdg_classes",
    "hs_sections",
    "hs_chapters",
    "hs_headings",
)


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str, *cols: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(*cols, name=op.f(f"pk_{table}"))


def _trgm(name: str, table: str, column: str) -> None:
    op.create_index(
        name, table, [column], postgresql_using="gin", postgresql_ops={column: "gin_trgm_ops"}
    )


def upgrade() -> None:
    op.create_table(
        "currencies",
        sa.Column("code", sa.CHAR(3), nullable=False),
        sa.Column("numeric", sa.CHAR(3), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("minor_units", sa.SmallInteger(), nullable=True),
        _pk("currencies", "code"),
        _ck("currencies", "code_format", "code ~ '^[A-Z]{3}$'"),
        _ck("currencies", "minor_units_range", "minor_units BETWEEN 0 AND 4"),
    )
    op.create_table(
        "countries",
        sa.Column("iso2", sa.CHAR(2), nullable=False),
        sa.Column("iso3", sa.CHAR(3), nullable=False),
        sa.Column("numeric", sa.CHAR(3), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("region", sa.Text(), nullable=True),
        sa.Column("subregion", sa.Text(), nullable=True),
        sa.Column("default_currency", sa.CHAR(3), nullable=True),
        sa.Column("eu_member", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("phone_prefix", sa.Text(), nullable=True),
        _pk("countries", "iso2"),
        sa.ForeignKeyConstraint(
            ["default_currency"],
            ["currencies.code"],
            name=op.f("fk_countries_default_currency_currencies"),
        ),
        sa.UniqueConstraint("iso3", name=op.f("uq_countries_iso3")),
        sa.UniqueConstraint("numeric", name=op.f("uq_countries_numeric")),
        _ck("countries", "iso2_format", "iso2 ~ '^[A-Z]{2}$'"),
        _ck("countries", "iso3_format", "iso3 ~ '^[A-Z]{3}$'"),
        _ck("countries", "numeric_format", "numeric ~ '^[0-9]{3}$'"),
    )
    op.create_table(
        "ports",
        sa.Column("unlocode", sa.CHAR(5), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_ascii", sa.Text(), nullable=False),
        sa.Column("country_code", sa.CHAR(2), nullable=False),
        sa.Column("subdivision", sa.String(3), nullable=True),
        sa.Column("function_code", sa.CHAR(8), nullable=False),
        sa.Column("is_seaport", sa.Boolean(), nullable=False),
        sa.Column("is_rail", sa.Boolean(), nullable=False),
        sa.Column("is_road", sa.Boolean(), nullable=False),
        sa.Column("is_airport", sa.Boolean(), nullable=False),
        sa.Column("is_icd", sa.Boolean(), nullable=False),
        sa.Column("iata_code", sa.String(3), nullable=True),
        sa.Column("status", sa.CHAR(2), nullable=True),
        sa.Column("latitude", sa.Numeric(8, 5), nullable=True),
        sa.Column("longitude", sa.Numeric(9, 5), nullable=True),
        sa.Column("coordinates_source", sa.Text(), nullable=True),
        _pk("ports", "unlocode"),
        sa.ForeignKeyConstraint(
            ["country_code"], ["countries.iso2"], name=op.f("fk_ports_country_code_countries")
        ),
        _ck("ports", "unlocode_format", "unlocode ~ '^[A-Z]{2}[A-Z2-9]{3}$'"),
        _ck("ports", "unlocode_country", "left(unlocode, 2) = country_code"),
        _ck("ports", "latitude_range", "latitude BETWEEN -90 AND 90"),
        _ck("ports", "longitude_range", "longitude BETWEEN -180 AND 180"),
        _ck(
            "ports",
            "coordinates_complete",
            "(latitude IS NULL) = (longitude IS NULL)"
            " AND (latitude IS NULL) = (coordinates_source IS NULL)",
        ),
        _ck("ports", "coord_source", f"coordinates_source IN ({_COORD_SOURCES})"),
    )
    op.create_index(op.f("ix_ports_country_code"), "ports", ["country_code"])
    op.create_index("ix_ports_name_unlocode", "ports", ["name", "unlocode"])
    _trgm("ix_ports_name_ascii_trgm", "ports", "name_ascii")

    op.create_table(
        "incoterms",
        sa.Column("code", sa.CHAR(3), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("version", sa.String(4), nullable=False),
        sa.Column("transport_scope", sa.Text(), nullable=False),
        sa.Column("place_type", sa.Text(), nullable=False),
        sa.Column("risk_transfer", sa.Text(), nullable=False),
        sa.Column("cost_transfer", sa.Text(), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False),
        _pk("incoterms", "code"),
        _ck("incoterms", "scope", f"transport_scope IN ({_SCOPES})"),
        _ck("incoterms", "place_type", f"place_type IN ({_PLACE_TYPES})"),
    )
    op.create_table(
        "units",
        sa.Column("code", sa.String(3), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("factor_to_base", sa.Numeric(24, 12), nullable=True),
        sa.Column("is_base", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _pk("units", "code"),
        _ck("units", "kind", f"kind IN ({_UNIT_KINDS})"),
        _ck("units", "factor_positive", "factor_to_base > 0"),
        _ck("units", "base_factor_one", "NOT is_base OR factor_to_base = 1"),
    )
    op.create_index(op.f("ix_units_kind"), "units", ["kind"])
    op.create_index(
        "uq_units_base_per_kind",
        "units",
        ["kind"],
        unique=True,
        postgresql_where=sa.text("is_base"),
    )
    op.create_table(
        "package_types",
        sa.Column("code", sa.String(2), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("numeric_code", sa.Text(), nullable=True),
        _pk("package_types", "code"),
    )
    op.create_table(
        "container_types",
        sa.Column("code", sa.CHAR(4), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("length_ft", sa.SmallInteger(), nullable=False),
        sa.Column("height_ft", sa.Numeric(4, 2), nullable=False),
        sa.Column("teu", sa.Numeric(4, 2), nullable=False),
        sa.Column("type_group", sa.Text(), nullable=False),
        sa.Column("is_reefer", sa.Boolean(), nullable=False),
        sa.Column("is_open_top", sa.Boolean(), nullable=False),
        sa.Column("is_tank", sa.Boolean(), nullable=False),
        _pk("container_types", "code"),
        _ck("container_types", "type_group", f"type_group IN ({_CONTAINER_GROUPS})"),
        _ck(
            "container_types",
            "dimensions_positive",
            "length_ft > 0 AND height_ft > 0 AND teu > 0",
        ),
    )
    op.create_table(
        "imdg_classes",
        sa.Column("code", sa.String(3), nullable=False),
        sa.Column("class_number", sa.SmallInteger(), nullable=False),
        sa.Column("parent_code", sa.String(3), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _pk("imdg_classes", "code"),
        sa.ForeignKeyConstraint(
            ["parent_code"],
            ["imdg_classes.code"],
            name=op.f("fk_imdg_classes_parent_code_imdg_classes"),
        ),
        _ck("imdg_classes", "class_number_range", "class_number BETWEEN 1 AND 9"),
        _ck("imdg_classes", "code_format", "code ~ '^[1-9](\\.[1-6])?$'"),
    )
    op.create_table(
        "hs_sections",
        sa.Column("code", sa.String(5), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _pk("hs_sections", "code"),
        sa.UniqueConstraint("number", name=op.f("uq_hs_sections_number")),
    )
    op.create_table(
        "hs_chapters",
        sa.Column("code", sa.CHAR(2), nullable=False),
        sa.Column("section_code", sa.String(5), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _pk("hs_chapters", "code"),
        sa.ForeignKeyConstraint(
            ["section_code"],
            ["hs_sections.code"],
            name=op.f("fk_hs_chapters_section_code_hs_sections"),
        ),
        _ck("hs_chapters", "code_format", "code ~ '^[0-9]{2}$'"),
    )
    op.create_index(op.f("ix_hs_chapters_section_code"), "hs_chapters", ["section_code"])
    _trgm("ix_hs_chapters_description_trgm", "hs_chapters", "description")
    op.create_table(
        "hs_headings",
        sa.Column("code", sa.CHAR(4), nullable=False),
        sa.Column("chapter_code", sa.CHAR(2), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _pk("hs_headings", "code"),
        sa.ForeignKeyConstraint(
            ["chapter_code"],
            ["hs_chapters.code"],
            name=op.f("fk_hs_headings_chapter_code_hs_chapters"),
        ),
        _ck("hs_headings", "code_format", "code ~ '^[0-9]{4}$'"),
        _ck("hs_headings", "code_in_chapter", "left(code, 2) = chapter_code"),
    )
    op.create_index(op.f("ix_hs_headings_chapter_code"), "hs_headings", ["chapter_code"])
    _trgm("ix_hs_headings_description_trgm", "hs_headings", "description")

    for table in TABLES:
        for stmt in reference_table_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
