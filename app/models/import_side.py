"""The import side (ADR 0283): pre-alerts on import shipments, advance filings tracked against the
destination pack's deadlines, and the duty and tax lines of an import customs declaration.

Import shipments are ordinary `shipments` with `trade_direction = 'import'` (ADR 0003); nothing
here adds a shipment table. Advance filings are records created from the pack's `AdvanceFiling`
facts (`app.packs.facts`): EximFlow tracks who files what by when and what they reported, and never
files anything with a government system (hard rule 9). Duty lines hang off the lines of an import
declaration, one per levy, in the declaration's base currency. Landed cost is computed on read and
has no table.

All three tables are tenant data under forced RLS (migration 0354).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import AdvanceFilingStatus, DutySource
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
from app.packs.facts import FactStatus, FilingParty

# A levy rate is a percentage of its base, like `ImportLevy.rate` (7.5 means 7.5 %).
LevyRate = Numeric(9, 4)


class ShipmentPreAlert(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base
):
    """The shipper's or forwarder's notice that goods are on their way to us: transport document,
    dates, vessel or flight, and which documents came with it."""

    __tablename__ = "shipment_pre_alerts"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(documents) = 'array'", name="documents_array"),
        Index("ix_shipment_pre_alerts_shipment", "tenant_id", "shipment_id", "received_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    received_at: Mapped[datetime]
    from_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    transport_doc_no: Mapped[str | None] = mapped_column(String(64), default=None)
    etd: Mapped[datetime | None] = mapped_column(default=None)
    eta: Mapped[datetime | None] = mapped_column(default=None)
    vessel_or_flight: Mapped[str | None] = mapped_column(String(100), default=None)
    # [{"document_type": "CI", "document_id": "<uuid>" | null, "received": true}]
    documents: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class AdvanceFilingRecord(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """One advance filing a shipment needs (a pack `AdvanceFiling` deadline for its mode and
    variant), who files it and what they reported. Named to avoid `app.packs.facts.AdvanceFiling`.
    """

    __tablename__ = "advance_filings"
    __table_args__ = (
        enum_check("filer", FilingParty, nullable=True),
        enum_check("status", AdvanceFilingStatus),
        enum_check("fact_status", FactStatus),
        # One live record per filing and variant on a shipment.
        Index(
            "uq_advance_filings_live",
            "tenant_id",
            "shipment_id",
            "code",
            "variant",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_advance_filings_due", "tenant_id", "status", "due_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    # The pack the facts came from (`CountryPack.code`) and the filing as the pack names it.
    pack: Mapped[str] = mapped_column(String(4))
    code: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(200))
    # The pack deadline row this record follows (`FilingDeadline.mode/variant/event`).
    mode: Mapped[str] = mapped_column(String(16))
    variant: Mapped[str] = mapped_column(
        String(32), default="default", server_default=text("'default'")
    )
    event: Mapped[str] = mapped_column(String(16))
    filer: Mapped[str | None] = mapped_column(String(24), default=None)
    filer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    # Null until the event's date is known; `due_rule` is the deadline in the source's words.
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    due_rule: Mapped[str] = mapped_column(Text)
    time_zone: Mapped[str | None] = mapped_column(String(64), default=None)
    status: Mapped[str] = mapped_column(
        String(16), default=AdvanceFilingStatus.PENDING, server_default=text("'pending'")
    )
    # What the filer reported: their reference and when they filed, or why it wasn't needed.
    reference: Mapped[str | None] = mapped_column(String(64), default=None)
    filed_at: Mapped[datetime | None] = mapped_column(default=None)
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # The provenance of the pack fact at creation (ADR 0230): verified, or still to verify (what).
    fact_status: Mapped[str] = mapped_column(String(16))
    fact_verify: Mapped[str | None] = mapped_column(Text, default=None)


class CustomsDutyLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One levy (duty or tax) on one line of an import declaration, in the declaration's base
    currency. `recoverable` is copied from the pack's levy (creditable as input tax)."""

    __tablename__ = "customs_duty_lines"
    __table_args__ = (
        enum_check("source", DutySource),
        enum_check("fact_status", FactStatus, nullable=True),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("base_amount >= 0", name="base_not_negative"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint("rate IS NULL OR rate >= 0", name="rate_not_negative"),
        Index(
            "uq_customs_duty_lines_levy",
            "tenant_id",
            "declaration_line_id",
            "levy_code",
            unique=True,
        ),
    )

    declaration_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_declaration_lines.id", ondelete="CASCADE")
    )
    levy_code: Mapped[str] = mapped_column(String(32))
    levy_name: Mapped[str] = mapped_column(String(120))
    # Levies apply in order: a later levy's base can include earlier ones (`ImportLevy.base`).
    position: Mapped[int] = mapped_column(SmallInteger)
    base_amount: Mapped[Decimal]
    # Percentage of `base_amount` (7.5 = 7.5 %); null for a levy entered as an amount only.
    rate: Mapped[Decimal | None] = mapped_column(LevyRate, default=None)
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(CHAR(3))
    recoverable: Mapped[bool | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(16))
    fact_status: Mapped[str | None] = mapped_column(String(16), default=None)
