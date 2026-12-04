"""Letters of credit (UCP 600 / ISBP 821) with MT700 tags, parsed 46A/47A and amendments."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.bank_constants import LCLinkType, ScrutinyDecision
from app.core.rules_constants import (
    LCAmendmentStatus,
    LCConditionKind,
    LCRole,
    LCStatus,
    ShipmentTerm,
)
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

Pct = Numeric(5, 2)


class LetterOfCredit(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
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
        CheckConstraint(
            "opening_settled_amount >= 0 AND opening_settled_amount <= opening_drawn_amount",
            name="opening_utilisation_range",
        ),
        # --- #349 import lc (ADR 0397): the role, its links, and no LC number before issue.
        enum_check("role", LCRole),
        CheckConstraint(
            "role = 'applicant' OR (purchase_order_id IS NULL AND beneficiary_party_id IS NULL)",
            name="applicant_links",
        ),
        CheckConstraint("role = 'beneficiary' OR sales_order_id IS NULL", name="beneficiary_links"),
        CheckConstraint(
            "lc_number IS NOT NULL OR (role = 'applicant'"
            " AND status IN ('application_draft', 'applied', 'cancelled'))",
            name="number_when_issued",
        ),
    )

    # RESTRICT: an LC is a bank record; it is never cascaded away (ADR 0040).
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None
    )
    status: Mapped[str] = mapped_column(String(24), default=LCStatus.RECEIVED)
    # None only on an applicant LC the bank hasn't issued yet (ADR 0397 §2).
    lc_number: Mapped[str | None] = mapped_column(String(35))  # 20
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
    # None for an LC entered by hand (ADR 0099).
    raw_text: Mapped[str | None] = mapped_column(Text, default=None)
    tags: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    parse_warnings: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    amendment_count: Mapped[int] = mapped_column(default=0)
    # Lifecycle (ADR 0099): why it was cancelled or closed, and when the status last changed.
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)
    status_changed_at: Mapped[datetime | None] = mapped_column(default=None)
    # Drawn and settled before the workspace started, on presentations that aren't in EximFlow
    # (an imported open LC, ADR 0114). Utilisation adds them to the drawings recorded here.
    opening_drawn_amount: Mapped[Decimal] = mapped_column(
        default=Decimal(0), server_default=text("0")
    )
    opening_settled_amount: Mapped[Decimal] = mapped_column(
        default=Decimal(0), server_default=text("0")
    )
    # The scrutiny's own ETag (`GET/PUT /letters-of-credit/{id}/scrutiny`).
    scrutiny_version: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # --- #349 import lc (ADR 0397): beneficiary (export LC received) or applicant (import LC we
    # apply for), the import purchase order it pays for and the supplier it favours.
    role: Mapped[str] = mapped_column(
        String(12), default=LCRole.BENEFICIARY, server_default=text("'beneficiary'")
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), default=None
    )
    beneficiary_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    # --- end #349


class LCLink(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base):
    """An LC covers sales orders and shipments (LC-06). Archived on unlink, never deleted."""

    __tablename__ = "lc_links"
    __table_args__ = (
        enum_check("link_type", LCLinkType),
        CheckConstraint(
            "(link_type = 'sales_order' AND sales_order_id IS NOT NULL AND shipment_id IS NULL)"
            " OR (link_type = 'shipment' AND shipment_id IS NOT NULL AND sales_order_id IS NULL)",
            name="one_target",
        ),
        Index(
            "uq_lc_links_sales_order",
            "lc_id",
            "sales_order_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL AND sales_order_id IS NOT NULL"),
        ),
        Index(
            "uq_lc_links_shipment",
            "lc_id",
            "shipment_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL AND shipment_id IS NOT NULL"),
        ),
    )

    lc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="CASCADE"), index=True
    )
    link_type: Mapped[str] = mapped_column(String(16))
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )


class LCScrutinyItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A person's decision on one clause of the LC (LC-03c), with the clause text it was made on."""

    __tablename__ = "lc_scrutiny_items"
    __table_args__ = (
        enum_check("decision", ScrutinyDecision),
        UniqueConstraint("lc_id", "clause_key", name="uq_lc_scrutiny_items_clause"),
    )

    lc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="CASCADE"), index=True
    )
    clause_key: Mapped[str] = mapped_column(String(16))
    decision: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text, default=None)
    # The wording we want instead (decision `amend`), for the amendment request (LC-04).
    proposed_text: Mapped[str | None] = mapped_column(Text, default=None)
    clause_text: Mapped[str] = mapped_column(Text)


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
