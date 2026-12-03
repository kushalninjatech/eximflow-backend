"""master lists: the workspace's own units, package types and places

Revision ID: 0302
Revises: 0122
Create Date: 2026-12-03

ADR 0255. One tenant table (forced RLS) with a `kind` discriminator and kind-specific nullable
columns. `code` is unique per tenant and kind among live (not archived) entries; CHECKs keep the
other kinds' columns null and the value sets in line with their StrEnums (frozen copies below).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0302"
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "master_list_entries"
KINDS = ("unit", "package_type", "place")
PLACE_KINDS = ("icd", "cfs", "terminal", "warehouse", "border")
UNIT_KINDS = ("weight", "volume", "length", "area", "count", "packaging")
CODE_PATTERN = "^[A-Z0-9][A-Z0-9_-]{1,15}$"


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _only_for(kind: str, columns: Sequence[str]) -> str:
    return f"kind = '{kind}' OR (" + " AND ".join(f"{c} IS NULL" for c in columns) + ")"


def _check(name: str, expr: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expr, name=op.f(f"ck_{TABLE}_{name}"))


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("unit_kind", sa.String(length=16), nullable=True),
        sa.Column("symbol", sa.String(length=16), nullable=True),
        sa.Column("base_code", sa.String(length=3), nullable=True),
        sa.Column("factor_to_base", sa.Numeric(precision=24, scale=10), nullable=True),
        sa.Column("length_cm", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("width_cm", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("height_cm", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("tare_kg", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("subdivision", sa.String(length=10), nullable=True),
        sa.Column("place_kind", sa.String(length=16), nullable=True),
        sa.Column("nearest_port", sa.String(length=5), nullable=True),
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
        _check("kind_valid", f"kind IN ({_in(KINDS)})"),
        _check("place_kind_valid", f"place_kind IS NULL OR place_kind IN ({_in(PLACE_KINDS)})"),
        _check("unit_kind_valid", f"unit_kind IS NULL OR unit_kind IN ({_in(UNIT_KINDS)})"),
        _check("code_format", f"code ~ '{CODE_PATTERN}'"),
        _check(
            "unit_columns",
            _only_for("unit", ("unit_kind", "symbol", "base_code", "factor_to_base")),
        ),
        _check(
            "package_columns",
            _only_for("package_type", ("length_cm", "width_cm", "height_cm", "tare_kg")),
        ),
        _check(
            "place_columns",
            _only_for("place", ("country_code", "subdivision", "place_kind", "nearest_port")),
        ),
        _check(
            "unit_complete",
            "kind <> 'unit' OR (unit_kind IS NOT NULL AND base_code IS NOT NULL"
            " AND factor_to_base IS NOT NULL)",
        ),
        _check(
            "place_complete",
            "kind <> 'place' OR (country_code IS NOT NULL AND place_kind IS NOT NULL)",
        ),
        _check("factor_positive", "factor_to_base > 0"),
        _check(
            "dimensions_valid",
            "(length_cm IS NULL OR length_cm > 0) AND (width_cm IS NULL OR width_cm > 0)"
            " AND (height_cm IS NULL OR height_cm > 0) AND (tare_kg IS NULL OR tare_kg >= 0)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index(op.f(f"ix_{TABLE}_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(
        f"uq_{TABLE}_code",
        TABLE,
        ["tenant_id", "kind", "code"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(f"ix_{TABLE}_list", TABLE, ["tenant_id", "kind", "code", "id"])
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(f"ix_{TABLE}_list", table_name=TABLE)
    op.drop_index(f"uq_{TABLE}_code", table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)
