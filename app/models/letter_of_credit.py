"""Letters of credit (UCP 600 / ISBP 821) with MT700 tags, parsed 46A/47A and amendments."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.rules_constants import LCAmendmentStatus, LCConditionKind, LCStatus, ShipmentTerm
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

Pct = Numeric(5, 2)


class LetterOfCredit(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "letters_of_credit"
    __table_args__ = (
        enum_check("status", LCStatus),
        enum_check("partial_shipments", ShipmentTerm, nullable=True),
        enum_check("transhipment", ShipmentTerm, nullable=True),
        UniqueConstraint("tenant_id", "lc_number", name="uq_letters_of_credit_tenant_number"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        CheckConstraint("amount >= 0", name="amount_not_negative"),
        CheckConstraint(
            "tolerance_plus_pct BETWEEN 0 AND 100 AND tolerance_minus_pct BETWEEN 0 AND 100",
            name="tolerance_range",
        ),
        CheckConstraint("presentation_days BETWEEN 0 AND 365", name="presentation_days_range"),
    )

    # RESTRICT: an LC is a bank record; it is never cascaded away (ADR 0040).
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None
    )
    status: Mapped[str] = mapped_column(String(24), default=LCStatus.RECEIVED)
    lc_number: Mapped[str] = mapped_column(String(35))  # 20
    sequence: Mapped[str | None] = mapped_column(String(10), default=None)  # 27
    form: Mapped[str | None] = mapped_column(String(100), default=None)  # 40A
    issue_date: Mapped[date | None] = mapped_column(default=None)  # 31C
    applicable_rules: Mapped[str | None] = mapped_column(String(100), default=None)  # 40E
    expiry_date: Mapped[date]  # 31D
    expiry_place: Mapped[str | None] = mapped_column(String(100), default=None)  # 31D
    issuing_bank: Mapped[str | None] = mapped_column(Text, default=None)  # 51a
    applicant: Mapped[str | None] = mapped_column(Text, default=None)  # 50
    beneficiary: Mapped[str | None] = mapped_column(Text, default=None)  # 59
    currency: Mapped[str] = mapped_column(String(3))  # 32B
    amount: Mapped[Decimal]  # 32B
    tolerance_plus_pct: Mapped[Decimal] = mapped_column(Pct, default=Decimal(0))  # 39A
    tolerance_minus_pct: Mapped[Decimal] = mapped_column(Pct, default=Decimal(0))  # 39A
    additional_amounts: Mapped[str | None] = mapped_column(Text, default=None)  # 39C
    available_with_by: Mapped[str | None] = mapped_column(Text, default=None)  # 41a
    draft_terms: Mapped[str | None] = mapped_column(Text, default=None)  # 42C
    drawee: Mapped[str | None] = mapped_column(Text, default=None)  # 42a
    mixed_payment: Mapped[str | None] = mapped_column(Text, default=None)  # 42M
    deferred_payment: Mapped[str | None] = mapped_column(Text, default=None)  # 42P
    partial_shipments: Mapped[str | None] = mapped_column(String(16), default=None)  # 43P
    partial_shipments_text: Mapped[str | None] = mapped_column(Text, default=None)
    transhipment: Mapped[str | None] = mapped_column(String(16), default=None)  # 43T
    transhipment_text: Mapped[str | None] = mapped_column(Text, default=None)
    place_of_receipt: Mapped[str | None] = mapped_column(Text, default=None)  # 44A
    port_of_loading: Mapped[str | None] = mapped_column(Text, default=None)  # 44E
    port_of_discharge: Mapped[str | None] = mapped_column(Text, default=None)  # 44F
    final_destination: Mapped[str | None] = mapped_column(Text, default=None)  # 44B
    latest_shipment_date: Mapped[date | None] = mapped_column(default=None)  # 44C
    shipment_period: Mapped[str | None] = mapped_column(Text, default=None)  # 44D
    goods_description: Mapped[str | None] = mapped_column(Text, default=None)  # 45A
    documents_required_text: Mapped[str | None] = mapped_column(Text, default=None)  # 46A
    additional_conditions_text: Mapped[str | None] = mapped_column(Text, default=None)  # 47A
    charges: Mapped[str | None] = mapped_column(Text, default=None)  # 71D
    presentation_days: Mapped[int] = mapped_column(default=21)  # 48
    presentation_text: Mapped[str | None] = mapped_column(Text, default=None)  # 48
    confirmation: Mapped[str | None] = mapped_column(String(100), default=None)  # 49
    reimbursing_bank: Mapped[str | None] = mapped_column(Text, default=None)  # 53a
    advise_through: Mapped[str | None] = mapped_column(Text, default=None)  # 57a
    instructions: Mapped[str | None] = mapped_column(Text, default=None)  # 78
    sender_to_receiver: Mapped[str | None] = mapped_column(Text, default=None)  # 72Z
    # The message as received and every tag verbatim: nothing is lost if a field isn't typed.
    raw_text: Mapped[str] = mapped_column(Text)
    tags: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    parse_warnings: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    amendment_count: Mapped[int] = mapped_column(default=0)


class LCRequiredDocument(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """46A, one row per required document."""

    __tablename__ = "lc_required_documents"
    __table_args__ = (
        UniqueConstraint("lc_id", "position", name="uq_lc_required_documents_position"),
        CheckConstraint("jsonb_typeof(required_fields) = 'object'", name="fields_object"),
    )

    lc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    document_type_code: Mapped[str] = mapped_column(String(32))
    originals: Mapped[int | None] = mapped_column(default=None)
    copies: Mapped[int | None] = mapped_column(default=None)
    full_set: Mapped[bool] = mapped_column(default=False)
    issuer: Mapped[str | None] = mapped_column(Text, default=None)
    required_fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Applicant-controlled ("soft") clause: hard to comply with, consider an amendment.
    is_risky: Mapped[bool] = mapped_column(default=False)
    raw_clause: Mapped[str] = mapped_column(Text)


class LCCondition(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """47A, one row per additional condition."""

    __tablename__ = "lc_conditions"
    __table_args__ = (
        enum_check("kind", LCConditionKind),
        UniqueConstraint("lc_id", "position", name="uq_lc_conditions_position"),
        CheckConstraint("jsonb_typeof(params) = 'object'", name="params_object"),
    )

    lc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    applies_to: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    kind: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    is_risky: Mapped[bool] = mapped_column(default=False)
    raw_clause: Mapped[str] = mapped_column(Text)


class LCAmendment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """An MT707. Accepting one is always a person's decision (BUILD_PROMPT §10)."""

    __tablename__ = "lc_amendments"
    __table_args__ = (
        enum_check("status", LCAmendmentStatus),
        UniqueConstraint("lc_id", "amendment_no", name="uq_lc_amendments_number"),
        CheckConstraint("jsonb_typeof(changes) = 'object'", name="changes_object"),
        CheckConstraint("(status = 'pending') = (decided_by IS NULL)", name="decided_has_person"),
    )

    lc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="CASCADE"), index=True
    )
    amendment_no: Mapped[int]
    date_of_amendment: Mapped[date | None] = mapped_column(default=None)  # 30
    raw_text: Mapped[str] = mapped_column(Text)
    # {field: {"from": old, "to": new}} as computed against the LC when the amendment arrived.
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    unsupported_tags: Mapped[list[str]] = mapped_column(ARRAY(String(8)), default=list)
    status: Mapped[str] = mapped_column(String(16), default=LCAmendmentStatus.PENDING)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_note: Mapped[str | None] = mapped_column(Text, default=None)
