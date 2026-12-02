"""Legal entities inside a workspace, the members limited to some of them, inter-company links
and locations (branches, plants, warehouses) (ADR 0130)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.masters_constants import LocationKind
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin


class LegalEntity(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """One legal company of the workspace: its profile, country pack and base currency. Every
    workspace has exactly one default entity, which mirrors the workspace's company profile."""

    __tablename__ = "legal_entities"
    __table_args__ = (
        CheckConstraint(
            "fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_year_start_month_valid"
        ),
        CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9-]{0,11}$'", name="code_format"),
        CheckConstraint("NOT (is_default AND archived_at IS NOT NULL)", name="default_live"),
        Index(
            "uq_legal_entities_default",
            "tenant_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index(
            "uq_legal_entities_code",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "uq_legal_entities_party",
            "tenant_id",
            "party_id",
            unique=True,
            postgresql_where=text("party_id IS NOT NULL AND archived_at IS NULL"),
        ),
    )

    code: Mapped[str] = mapped_column(String(12))
    legal_name: Mapped[str] = mapped_column(String(300))
    trade_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # {"line1", "line2", "city", "region", "postal_code", "country"}
    registered_address: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # ISO alpha-2; its country pack validates the entity's registrations (hard rule 9).
    country: Mapped[str] = mapped_column(String(2))
    base_currency: Mapped[str] = mapped_column(String(3))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    fiscal_year_start_month: Mapped[int] = mapped_column(default=1)
    is_default: Mapped[bool] = mapped_column(default=False)
    # The party that stands for this entity when another entity trades with it.
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class MembershipEntity(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A member limited to some entities has one row per entity (no rows = every entity). The
    lowest `position` is the member's home entity."""

    __tablename__ = "membership_entities"
    __table_args__ = (UniqueConstraint("membership_id", "entity_id"),)

    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), index=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(default=0)


class IntercompanyLink(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A sale by one entity that is a purchase by another (ADR 0130 §5)."""

    __tablename__ = "intercompany_links"
    __table_args__ = (
        UniqueConstraint("sales_order_id"),
        UniqueConstraint("purchase_order_id"),
        CheckConstraint("seller_entity_id <> buyer_entity_id", name="two_entities"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT")
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT")
    )
    seller_entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"), index=True
    )
    buyer_entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"), index=True
    )


class Location(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """A branch, plant, warehouse or office of an entity, with its address and time zone. Its
    registrations (a GSTIN per state) are company registrations with `location_id`."""

    __tablename__ = "locations"
    __table_args__ = (
        enum_check("kind", LocationKind),
        Index(
            "uq_locations_code",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    line1: Mapped[str] = mapped_column(String(300))
    line2: Mapped[str | None] = mapped_column(String(300), default=None)
    city: Mapped[str] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120), default=None)
    postal_code: Mapped[str | None] = mapped_column(String(32), default=None)
    country: Mapped[str] = mapped_column(String(2))
    timezone: Mapped[str] = mapped_column(String(64))
    phone: Mapped[str | None] = mapped_column(String(32), default=None)
    email: Mapped[str | None] = mapped_column(String(320), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
