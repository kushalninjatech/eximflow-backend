"""The dangerous goods declaration of a shipment (SHP-20, ADR 0352): one per shipment, holding only
what a person adds to the products' DG data (who to call, who signs, where; per line the technical
name, limited quantity and net quantity). The products' DG data is never copied here."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class DgDeclaration(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """`line_details` maps a shipment line id (text) to what a person set for it:
    `{technical_name, limited_quantity, net_quantity, net_quantity_unit}`. `status` is `final`
    once a DGD was generated from the complete declaration; a later change returns it to `draft`
    with a revision reason."""

    __tablename__ = "dg_declarations"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'final')", name="status_valid"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(String(8), default="draft", server_default=text("'draft'"))
    emergency_contact_name: Mapped[str | None] = mapped_column(String(120), default=None)
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(32), default=None)
    signatory_name: Mapped[str | None] = mapped_column(String(120), default=None)
    signatory_position: Mapped[str | None] = mapped_column(String(120), default=None)
    place_of_signing: Mapped[str | None] = mapped_column(String(120), default=None)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    packing_certificate_name: Mapped[str | None] = mapped_column(String(120), default=None)
    additional_information: Mapped[str | None] = mapped_column(Text, default=None)
    line_details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None
    )
    # A plain id, like the SI draft's: the generated document row of the DGD.
    generated_document_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    doc_number: Mapped[str | None] = mapped_column(String(40), default=None)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
