"""Customs (ADR 0098): the broker's job per shipment, checklist versions the exporter reviews, and
customs declarations with their lines and events.

The core is generic: a declaration's type, its extra fields (`data`, line `data`) and its event
kinds are defined by the country pack of `country` (`app/packs/customs.py`). Nothing here is ever
filed with a government system; we record what the broker and customs did.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import TradeDirection
from app.core.customs_constants import (
    ChecklistStatus,
    CheckResult,
    CustomsDeclarationStatus,
    CustomsEffect,
    FindingDecision,
    RoundStatus,
)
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

Rate = Numeric(18, 6)


class CustomsJob(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """One per shipment: who the broker is, what we sent them, what they charge (CUS-02)."""

    __tablename__ = "customs_jobs"
    __table_args__ = (
        Index("uq_customs_jobs_shipment", "tenant_id", "shipment_id", unique=True),
        CheckConstraint("jsonb_typeof(documents_sent) = 'array'", name="documents_sent_array"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    broker_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    broker_job_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    # [{document_id, sent_on, via, note}] — no money here; charges have their own table.
    documents_sent: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class CustomsJobCharge(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "customs_job_charges"
    __table_args__ = (
        Index("uq_customs_job_charges_position", "job_id", "position", unique=True),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint("tax_amount IS NULL OR tax_amount >= 0", name="tax_not_negative"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customs_jobs.id", ondelete="CASCADE"))
    position: Mapped[int]
    description: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal]
    tax_amount: Mapped[Decimal | None] = mapped_column(default=None)
    invoice_ref: Mapped[str | None] = mapped_column(String(64), default=None)


class CustomsChecklist(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A version of the broker's draft declaration and the exporter's decision on it (CUS-03)."""

    __tablename__ = "customs_checklists"
    __table_args__ = (
        enum_check("status", ChecklistStatus),
        Index("uq_customs_checklists_version", "job_id", "version_no", unique=True),
        CheckConstraint("version_no >= 1", name="version_positive"),
        CheckConstraint("jsonb_typeof(corrections) = 'array'", name="corrections_array"),
        CheckConstraint(
            "(status IN ('approved', 'returned')) = (decided_at IS NOT NULL)",
            name="decided_has_time",
        ),
        CheckConstraint(
            "status <> 'returned' OR jsonb_array_length(corrections) > 0",
            name="returned_has_corrections",
        ),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_jobs.id", ondelete="CASCADE"), index=True
    )
    version_no: Mapped[int]
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default=ChecklistStatus.PENDING)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    # [{field, found, expected, note}] when returned.
    corrections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_note: Mapped[str | None] = mapped_column(Text, default=None)
    # --- #647 when the checklist was last compared with our records (None: never).
    compared_at: Mapped[datetime | None] = mapped_column(default=None)


class CustomsDeclaration(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """A customs declaration (India: shipping bill / bill of entry), generic core + pack data."""

    __tablename__ = "customs_declarations"
    __table_args__ = (
        enum_check("status", CustomsDeclarationStatus),
        enum_check("trade_direction", TradeDirection),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country_iso"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name="base_currency_iso"),
        CheckConstraint("value IS NULL OR value >= 0", name="value_not_negative"),
        CheckConstraint("base_value IS NULL OR base_value >= 0", name="base_value_not_negative"),
        CheckConstraint(
            "exchange_rate IS NULL OR exchange_rate > 0", name="exchange_rate_positive"
        ),
        CheckConstraint("value IS NULL OR currency IS NOT NULL", name="value_has_currency"),
        CheckConstraint(
            "status = 'draft' OR status = 'cancelled' "
            "OR (number IS NOT NULL AND declaration_date IS NOT NULL)",
            name="filed_has_number",
        ),
        CheckConstraint(
            "(status = 'cancelled') = (cancel_reason IS NOT NULL)", name="cancel_has_reason"
        ),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_object"),
        Index("ix_customs_declarations_shipment", "tenant_id", "shipment_id"),
        Index("ix_customs_declarations_status", "tenant_id", "status", "type_code"),
        Index(
            "uq_customs_declarations_number",
            "tenant_id",
            "country",
            "type_code",
            "number",
            "declaration_date",
            unique=True,
            postgresql_where=text("number IS NOT NULL AND status <> 'cancelled'"),
        ),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    # The jurisdiction whose pack validates this declaration (ISO alpha-2).
    country: Mapped[str] = mapped_column(String(2))
    type_code: Mapped[str] = mapped_column(String(32))
    trade_direction: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default=CustomsDeclarationStatus.DRAFT)
    status_since: Mapped[datetime]
    number: Mapped[str | None] = mapped_column(String(35), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
    customs_office: Mapped[str | None] = mapped_column(String(16), default=None)
    value_basis: Mapped[str | None] = mapped_column(String(16), default=None)
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    value: Mapped[Decimal | None] = mapped_column(default=None)
    exchange_rate: Mapped[Decimal | None] = mapped_column(Rate, default=None)
    # The customs currency of the country (the pack's currency).
    base_currency: Mapped[str] = mapped_column(String(3))
    base_value: Mapped[Decimal | None] = mapped_column(default=None)
    # Pack-defined header fields, validated by the pack before every write.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Kept from the events for the register (CUS-01).
    cleared_on: Mapped[date | None] = mapped_column(Date, default=None)
    exited_on: Mapped[date | None] = mapped_column(Date, default=None)
    exit_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    cancel_reason: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class CustomsDeclarationLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "customs_declaration_lines"
    __table_args__ = (
        Index("uq_customs_declaration_lines_no", "declaration_id", "line_no", unique=True),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity IS NULL OR quantity >= 0", name="quantity_not_negative"),
        CheckConstraint("(quantity IS NULL) = (quantity_unit IS NULL)", name="quantity_has_unit"),
        CheckConstraint("value IS NULL OR value >= 0", name="value_not_negative"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_object"),
    )

    declaration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="CASCADE")
    )
    line_no: Mapped[int]
    description: Mapped[str] = mapped_column(Text)
    tariff_code: Mapped[str | None] = mapped_column(String(16), default=None)
    quantity: Mapped[Decimal | None] = mapped_column(default=None)
    quantity_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    value: Mapped[Decimal | None] = mapped_column(default=None)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), default=None, index=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class CustomsDeclarationEvent(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """What customs or the carrier did (IN: LEO, EGM, out of charge, amendment). Append-only."""

    __tablename__ = "customs_declaration_events"
    __table_args__ = (enum_check("effect", CustomsEffect),)

    declaration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="CASCADE"), index=True
    )
    # The pack's event kind ("leo", "egm"...) and what it means to the core.
    kind: Mapped[str] = mapped_column(String(32))
    effect: Mapped[str] = mapped_column(String(16))
    occurred_on: Mapped[date] = mapped_column(Date)
    ref: Mapped[str | None] = mapped_column(String(64), default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)


# --- #647 checklist check (ADR 0720)
class CustomsChecklistFinding(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """One field (or item line) of a checklist version compared with our records (CUS-03).

    Written by the comparison; only a person's decision route writes `decision`."""

    __tablename__ = "customs_checklist_findings"
    __table_args__ = (
        enum_check("result", CheckResult),
        enum_check("round_status", RoundStatus, nullable=True),
        enum_check("decision", FindingDecision, nullable=True),
        CheckConstraint("(decision IS NULL) = (decided_at IS NULL)", name="decided_has_time"),
        CheckConstraint(
            "decision IS NULL OR result IN ('blocking', 'check')", name="decision_decidable"
        ),
        UniqueConstraint(
            "checklist_id", "field_key", "row_ref", postgresql_nulls_not_distinct=True
        ),
    )

    checklist_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_checklists.id", ondelete="CASCADE"), index=True
    )
    field_key: Mapped[str] = mapped_column(String(80))
    row_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    result: Mapped[str] = mapped_column(String(16))
    rule: Mapped[str] = mapped_column(String(48))
    checklist_value: Mapped[str | None] = mapped_column(Text, default=None)
    our_value: Mapped[str | None] = mapped_column(Text, default=None)
    our_source: Mapped[str | None] = mapped_column(String(48), default=None)
    document_field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_fields.id", ondelete="SET NULL"), default=None
    )
    checklist_confirmed: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    round_status: Mapped[str | None] = mapped_column(String(24), default=None)
    decision: Mapped[str | None] = mapped_column(String(16), default=None)
    decision_note: Mapped[str | None] = mapped_column(Text, default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
