"""LC terms sheets (ADR 0137): before the buyer opens a letter of credit, the clauses we can comply
with, built from the sales order, the rule packs and UCP 600 defaults, generated as a document
through compose. When the LC arrives its terms are compared with the sheet and the deviations are
flagged in the LC's scrutiny. Tenant-scoped with forced RLS (migration 0072)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.sell_constants import TermsSheetStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin


class LcTermsSheet(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "lc_terms_sheets"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "revision_no", name="uq_lc_terms_sheets_revision"),
        Index(
            "uq_lc_terms_sheets_live",
            "sales_order_id",
            unique=True,
            postgresql_where=text("status IN ('draft', 'sent')"),
        ),
        enum_check("status", TermsSheetStatus),
        CheckConstraint("revision_no >= 1", name="revision_positive"),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_has_time"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    # Printed number (series `lc_terms_sheet`); revisions keep it.
    ref: Mapped[str] = mapped_column(String(64))
    revision_no: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=TermsSheetStatus.DRAFT)
    # The clauses (an MT700-shaped `LcTermsSheetTerms`, validated on every write).
    terms: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # {clause: source} — order, rule pack, UCP 600 default, our default or a person.
    sources: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # The generated document (compose, type LC_TERMS).
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    sent_at: Mapped[datetime | None] = mapped_column(default=None)
    sent_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
