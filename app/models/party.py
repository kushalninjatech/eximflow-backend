"""Parties (customers, suppliers, forwarders, brokers, banks, carriers...), their addresses and
contacts. Master data lives once; documents are generated from it (BUILD_PROMPT §4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import AddressKind, Channel, PartyRole
from app.core.order_constants import IncotermCode
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_array_check,
    enum_check,
)


class Party(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "parties"
    __table_args__ = (
        enum_array_check("roles", PartyRole),
        enum_check("preferred_channel", Channel, nullable=True),
        enum_check("default_incoterm", IncotermCode, nullable=True),
        CheckConstraint("cardinality(roles) >= 1", name="has_role"),
        CheckConstraint(
            "(credit_limit_amount IS NULL) = (credit_limit_currency IS NULL)",
            name="credit_limit_has_currency",
        ),
        Index(
            "ix_parties_legal_name_trgm",
            "legal_name",
            postgresql_using="gin",
            postgresql_ops={"legal_name": "gin_trgm_ops"},
        ),
        Index("ix_parties_roles", "roles", postgresql_using="gin"),
    )

    legal_name: Mapped[str] = mapped_column(String(300))
    display_name: Mapped[str | None] = mapped_column(String(200), default=None)
    roles: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    country: Mapped[str] = mapped_column(String(2))
    # [{"type": "GSTIN", "value": "..."}]; validated by the country pack.
    tax_ids: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Used to spot lookalike sender domains in intake (BUILD_PROMPT §8.1).
    email_domains: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    website: Mapped[str | None] = mapped_column(String(300), default=None)
    default_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    payment_terms_days: Mapped[int | None] = mapped_column(default=None)
    credit_limit_amount: Mapped[Decimal | None] = mapped_column(default=None)
    credit_limit_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    preferred_channel: Mapped[str | None] = mapped_column(String(16), default=None)
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    is_active: Mapped[bool] = mapped_column(default=True)
    # Commercial defaults (PTY-03e): new quotations and orders start from these.
    default_incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    default_incoterm_place: Mapped[str | None] = mapped_column(String(200), default=None)
    payment_term_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payment_terms.id", ondelete="SET NULL"), default=None
    )
    # Set when this party was merged into another (the survivor): the redirect (ADR 0131).
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="SET NULL"), default=None
    )
    merged_at: Mapped[datetime | None] = mapped_column(default=None)
    # --- #299 salesperson: the member who looks after this buyer; new sales orders for it start
    # with this salesperson (ADR 0394, Sales section).
    salesperson_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), default=None, index=True
    )
    # --- end #299


class PartyAddress(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, Base):
    __tablename__ = "party_addresses"
    __table_args__ = (enum_check("kind", AddressKind),)

    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    line1: Mapped[str] = mapped_column(String(300))
    line2: Mapped[str | None] = mapped_column(String(300), default=None)
    city: Mapped[str] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120), default=None)
    postal_code: Mapped[str | None] = mapped_column(String(32), default=None)
    country: Mapped[str] = mapped_column(String(2))
    is_default: Mapped[bool] = mapped_column(default=False)


class Contact(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, ArchiveMixin, Base):
    __tablename__ = "contacts"
    __table_args__ = (enum_check("preferred_channel", Channel, nullable=True),)

    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    title: Mapped[str | None] = mapped_column(String(120), default=None)
    email: Mapped[str | None] = mapped_column(String(320), default=None)
    # E.164
    phone: Mapped[str | None] = mapped_column(String(32), default=None)
    whatsapp: Mapped[str | None] = mapped_column(String(32), default=None)
    preferred_channel: Mapped[str | None] = mapped_column(String(16), default=None)
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    is_primary: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
