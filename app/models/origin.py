"""Origin worksheets (ORG-01, ADR 0287): the evidence behind a preferential origin claim for one
product under one trade agreement.

A worksheet holds the product's HS code, its ex-works or FOB price, the bill of materials
(`inputs`: description, HS code, origin, value in the price currency, optional supplier and
evidence document) and the engine's result. The result is recomputed on every change. A person
confirms a passing worksheet, which locks it: a later edit archives it and creates the next
revision (`supersedes_id`, `revision_no`). Tenant data under forced RLS (migration 0358). Product
master data is not entity-scoped (ADR 0130), so neither is the worksheet.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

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
from app.rules.origin.model import OriginStatus, PriceBasis


class OriginWorksheet(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "origin_worksheets"
    __table_args__ = (
        enum_check("price_basis", PriceBasis),
        enum_check("result_status", OriginStatus),
        CheckConstraint("price_currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("price_amount > 0", name="price_positive"),
        CheckConstraint("hs_code ~ '^[0-9]{6,12}$'", name="hs_code_digits"),
        CheckConstraint("jsonb_typeof(inputs) = 'array'", name="inputs_array"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="validity_order"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("revision_no >= 1", name="revision_positive"),
        # Confirmed means a person decided, and only a passing worksheet can be confirmed.
        CheckConstraint(
            "(confirmed_at IS NULL) = (decided_by IS NULL)", name="confirmed_has_decider"
        ),
        CheckConstraint("confirmed_at IS NULL OR result_status = 'pass'", name="confirmed_passes"),
        CheckConstraint("supersedes_id IS NULL OR supersedes_id <> id", name="supersedes_not_self"),
        CheckConstraint("exporting_country ~ '^[A-Z]{2}$'", name="exporting_country_format"),
        CheckConstraint("importing_country ~ '^[A-Z]{2}$'", name="importing_country_format"),
        Index("ix_origin_worksheets_product", "tenant_id", "product_id", "created_at"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    agreement_code: Mapped[str] = mapped_column(String(32))
    # The product's classification the rule is looked up by (digits only).
    hs_code: Mapped[str] = mapped_column(String(12))
    price_basis: Mapped[str] = mapped_column(String(3))
    price_amount: Mapped[Decimal] = mapped_column()
    price_currency: Mapped[str] = mapped_column(String(3))
    # [{"description", "hs_code", "origin", "value", "currency", "supplier_party_id",
    #   "evidence_document_id"}]; values as exact decimal strings in the price currency.
    inputs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # The engine's `OriginResult` as JSON.
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result_status: Mapped[str] = mapped_column(String(4))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    # Set when a person confirms the passing worksheet; it is locked from then on.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The confirmed worksheet this revision replaced (archived when this one was created).
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("origin_worksheets.id", ondelete="RESTRICT"), default=None, index=True
    )
    revision_no: Mapped[int] = mapped_column(Integer, default=1)
    # The trading pair (ISO 3166-1 alpha-2, #739): checked against the agreement's parties and
    # their entry-into-force dates. Null when not given (older worksheets stay null).
    exporting_country: Mapped[str | None] = mapped_column(String(2), default=None)
    importing_country: Mapped[str | None] = mapped_column(String(2), default=None)
