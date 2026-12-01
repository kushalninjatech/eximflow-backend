"""SQLAlchemy declarative base + shared column mixins (ADR 0006)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, MetaData, Numeric, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.ids import new_id

# Stable constraint names, so Alembic autogenerate produces reviewable migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every `Mapped[datetime]` becomes timestamptz (UTC); every `Mapped[Decimal]` NUMERIC(18,4).
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads this class attribute
        datetime: DateTime(timezone=True),
        Decimal: Numeric(18, 4),
    }


class UUIDPrimaryKeyMixin:
    """UUIDv7: time-ordered, globally unique so a tenant can move cells (ADR 0003)."""

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuditMixin:
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class TenantMixin:
    """Every tenant-owned table. Its migration MUST also apply `app.db.rls.tenant_rls_sql`."""

    tenant_id: Mapped[uuid.UUID] = mapped_column(index=True)


class ArchiveMixin:
    """Records are archived, never deleted (ADR 0074): `DELETE` sets `archived_at`, lists hide
    archived rows by default and `POST …/restore` clears it."""

    archived_at: Mapped[datetime | None] = mapped_column(default=None)


class VersionMixin:
    """Optimistic concurrency for mutable aggregates (`ETag` / `If-Match`)."""

    version: Mapped[int] = mapped_column(default=1)


def _quoted(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


def enum_check(column: str, values: type[StrEnum], *, nullable: bool = False) -> CheckConstraint:
    """CHECK constraint standing in for a Postgres enum (ADR 0006). Named after the column."""
    expr = f"{column} IN ({_quoted(values)})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    return CheckConstraint(expr, name=f"{column}_valid")


def enum_array_check(column: str, values: type[StrEnum]) -> CheckConstraint:
    """Every element of a text[] column must be one of `values`."""
    return CheckConstraint(
        f"{column} <@ ARRAY[{_quoted(values)}]::varchar[]", name=f"{column}_valid"
    )
