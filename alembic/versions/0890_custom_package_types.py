"""product packings accept the workspace's own package types

Revision ID: 0890
Revises: 0872
Create Date: 2026-12-11

Written by hand (ticket #894; ADR 0255 amendment 2, ADR 0082).

A packing's `package_type` and `inner_package_type` may now hold a custom package type of the
workspace (master lists, at most 8 characters) besides a UN/ECE Rec 21 code: the columns widen
from `VARCHAR(2)` to `VARCHAR(8)` and their format CHECKs (from migration 0050, same names) take
the master-list code pattern capped at 8 characters. Foreign keys to `product_packings` are
unaffected by the width change.

The downgrade refuses while any packing holds a code that is not two letters/digits (cutting it
to two characters would silently change what was packed in); it names the count. FORCE ROW LEVEL
SECURITY hides rows even from the owner, so the count lifts it inside this migration's
transaction and puts it back (the pattern of migration 0610).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0890"
down_revision: str | None = "0872"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "product_packings"
COLUMNS = ("package_type", "inner_package_type")
OLD_PATTERN = "^[A-Z0-9]{2}$"
NEW_PATTERN = "^[A-Z0-9][A-Z0-9_-]{1,7}$"


def _name(column: str) -> str:
    return f"ck_{TABLE}_{column}_format"


def _check(column: str, pattern: str) -> str:
    match = f"{column} ~ '{pattern}'"
    return match if column == "package_type" else f"{column} IS NULL OR {match}"


def _replace(length: int, pattern: str) -> None:
    for column in COLUMNS:
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {_name(column)}")
    for column in COLUMNS:
        op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN {column} TYPE VARCHAR({length})")
    for column in COLUMNS:
        op.execute(
            f"ALTER TABLE {TABLE} ADD CONSTRAINT {_name(column)} CHECK ({_check(column, pattern)})"
        )


def _rows_with_custom_codes() -> int:
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    offending = " OR ".join(
        f"({column} IS NOT NULL AND {column} !~ '{OLD_PATTERN}')" for column in COLUMNS
    )
    count = int(
        op.get_bind()
        .execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {offending}"))
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    return count


def upgrade() -> None:
    _replace(8, NEW_PATTERN)


def downgrade() -> None:
    found = _rows_with_custom_codes()
    if found:
        raise RuntimeError(
            f"Migration 0890 can't be downgraded: {found} product packing(s) use a package type "
            "code that is not a two-character Rec 21 code. Cutting it would change what was "
            "packed in; change or remove those packings first."
        )
    _replace(2, OLD_PATTERN)
