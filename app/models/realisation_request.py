"""Extension, write-off and reduction requests for unrealised export proceeds (ADR 0375, RLS-05).

A request targets one or more invoices of the same currency (`realisation_request_invoices`) and
may reference realisation records (`realisation_request_links`). Its outcome is recorded, never
sent: an approved extension moves the linked open realisation records' deadlines; an approved
write-off or reduction is booked as one internal credit note per invoice (ADR 0102), linked on
the invoice row. All three tables are tenant data under forced RLS (migration 0464). The request
belongs to its invoices' legal entity (ADR 0130); its invoice and link rows follow it.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, func, text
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
from app.db.entities import EntityScopedMixin
from app.packs.base import RealisationRequestKind
from app.schemas.realisation_request import RealisationRequestStatus


class RealisationRequest(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "realisation_requests"
    __table_args__ = (
        Index("uq_realisation_requests_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("kind", RealisationRequestKind),
        enum_check("status", RealisationRequestStatus),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
        CheckConstraint("outstanding >= 0", name="outstanding_non_negative"),
        CheckConstraint(
            "kind <> 'extension' OR (requested_date IS NOT NULL AND amount IS NULL)",
            name="extension_has_date",
        ),
        CheckConstraint(
            "kind = 'extension' OR (amount IS NOT NULL AND requested_date IS NULL)",
            name="amount_request_has_amount",
        ),
        CheckConstraint(
            "status NOT IN ('approved', 'rejected') OR decided_on IS NOT NULL",
            name="decision_has_date",
        ),
        CheckConstraint(
            "status <> 'approved' OR bank_reference IS NOT NULL", name="approval_has_reference"
        ),
        CheckConstraint(
            "extended_deadline IS NULL OR (kind = 'extension' AND status = 'approved')",
            name="extended_deadline_when_approved",
        ),
        Index("ix_realisation_requests_status", "tenant_id", "status", "kind"),
        Index("ix_realisation_requests_created", "tenant_id", "created_at"),
    )

    # RRQ/26-27/0001, from the `realisation_request` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=RealisationRequestStatus.DRAFT)
    # The workspace's pack whose rule the request follows.
    pack_code: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(Text)
    # Extension: the new deadline asked for (and, once approved, `extended_deadline`).
    requested_date: Mapped[date | None] = mapped_column(Date, default=None)
    extended_deadline: Mapped[date | None] = mapped_column(Date, default=None)
    # Write-off / reduction: the amount, in the invoices' currency.
    amount: Mapped[Decimal | None] = mapped_column(default=None)
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # What the invoices still owed when the request was raised (or last re-checked).
    outstanding: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    # The letter to the bank and its approval (the letter ticket writes them).
    letter_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None, index=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None, index=True
    )
    bank_reference: Mapped[str | None] = mapped_column(String(64), default=None)
    decided_on: Mapped[date | None] = mapped_column(Date, default=None)
    decision_note: Mapped[str | None] = mapped_column(String(500), default=None)
    # [{"code": "above_pack_limit", ...}] from the pack's limits, advisory.
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )


class RealisationRequestInvoice(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """An invoice a request covers, in allocation order, with the credit note an approved
    write-off or reduction booked on it."""

    __tablename__ = "realisation_request_invoices"
    __table_args__ = (
        Index(
            "uq_realisation_request_invoices_request_invoice",
            "request_id",
            "invoice_id",
            unique=True,
        ),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint("outstanding_at_request >= 0", name="outstanding_non_negative"),
        CheckConstraint(
            "(credit_note_id IS NULL) = (credited_amount IS NULL)", name="note_has_amount"
        ),
        CheckConstraint(
            "credited_amount IS NULL OR credited_amount > 0", name="credited_amount_positive"
        ),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("realisation_requests.id", ondelete="CASCADE"), index=True
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column()
    outstanding_at_request: Mapped[Decimal] = mapped_column()
    credit_note_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoice_notes.id", ondelete="RESTRICT"), default=None, index=True
    )
    credited_amount: Mapped[Decimal | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RealisationRequestLink(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A realisation record a request names (an approved extension moves its deadline)."""

    __tablename__ = "realisation_request_links"
    __table_args__ = (
        Index(
            "uq_realisation_request_links_request_realisation",
            "request_id",
            "realisation_id",
            unique=True,
        ),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("realisation_requests.id", ondelete="CASCADE"), index=True
    )
    realisation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("realisation_records.id", ondelete="RESTRICT"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
