"""Buyer variants: a buyer's own choices for one document type (ADR 0358).

Not to be confused with `document_templates.variant`, a *named layout* picked per document. A buyer
variant records, once per (document type, buyer), which details the buyer's documents show, the
language they print in and the buyer's wording for a few slots.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.compose_constants import ComposeDocType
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


class TemplateBuyerVariant(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "template_buyer_variants"
    __table_args__ = (
        enum_check("document_type_code", ComposeDocType),
        CheckConstraint("locale ~ '^[a-z]{2}(-[A-Z]{2})?$'", name="locale_format"),
        # At most one live variant per document type and buyer.
        Index(
            "uq_template_buyer_variants_live",
            "tenant_id",
            "document_type_code",
            "party_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_template_buyer_variants_party", "party_id"),
    )

    document_type_code: Mapped[str] = mapped_column(String(20))
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id"))
    locale: Mapped[str] = mapped_column(String(8))
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_templates.id", ondelete="SET NULL"), default=None
    )
    # The six layout switches, always stored in full (defaults filled in on write).
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Plain-text wording by slot (declaration, payment_note, marks_note, footer).
    wording: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
