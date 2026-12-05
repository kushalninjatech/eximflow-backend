"""Export controls (ADR 0284): product classifications per control-list regime, the licences a
legal entity holds with their caps and balances, drawdowns of those licences per shipment, and
end-user statements. Record only: EximFlow never applies for a licence or files anything with an
authority (hard rule 9).

The regime is the code of a country pack's `ExportControlRegime` ("EAR", "EU_DUAL_USE"); packs are
code, so it is a plain column, checked by the service against the pack. Money is NUMERIC(18,4) with
its ISO 4217 currency; quantities carry their UN/ECE unit. All four tables are tenant data under
forced RLS (migration 0355).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CHAR, CheckConstraint, Date, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.export_control_constants import ClassificationMethod, DrawdownSource, LicenceKind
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


class ExportControlClassification(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """Where one product sits on one regime's list: a code (`5A002`), or not listed
    (`not_listed`, the regime's marker such as EAR99), against the list version in force. One
    live classification per product and regime."""

    __tablename__ = "export_control_classifications"
    __table_args__ = (
        enum_check("method", ClassificationMethod),
        # A listed product has its code; a not-listed one has none.
        CheckConstraint("not_listed = (code IS NULL)", name="code_or_not_listed"),
        CheckConstraint("length(trim(regime)) > 0", name="regime_not_blank"),
        CheckConstraint("code IS NULL OR length(trim(code)) > 0", name="code_not_blank"),
        CheckConstraint("length(trim(list_version)) > 0", name="list_version_not_blank"),
        Index(
            "uq_export_control_classifications_live",
            "tenant_id",
            "product_id",
            "regime",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_export_control_classifications_regime_code", "tenant_id", "regime", "code"),
        Index(
            "ix_export_control_classifications_review",
            "tenant_id",
            "review_on",
            postgresql_where=text("review_on IS NOT NULL AND archived_at IS NULL"),
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # Code of the pack's `ExportControlRegime` ("EAR", "EU_DUAL_USE", "SCOMET").
    regime: Mapped[str] = mapped_column(String(24))
    code: Mapped[str | None] = mapped_column(String(32), default=None)
    not_listed: Mapped[bool] = mapped_column()
    # The list version the classification was made against (the regime's `list_version`).
    list_version: Mapped[str] = mapped_column(String(120))
    method: Mapped[str] = mapped_column(String(16))
    # The person who classified it (or recorded the supplier's, authority's or advisor's view).
    classified_by: Mapped[uuid.UUID] = mapped_column()
    evidence_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None, index=True
    )
    # When to look at it again (a new list version, a product change).
    review_on: Mapped[date | None] = mapped_column(Date, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ExportLicence(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """A licence a legal entity holds under one regime: individual, global or general (OGEL,
    GAET), its validity, value and quantity caps with what has been drawn down, and the
    countries, end users and items it permits."""

    __tablename__ = "export_licences"
    __table_args__ = (
        enum_check("kind", LicenceKind),
        Index(
            "uq_export_licences_tenant_regime_number",
            "tenant_id",
            "regime",
            "number",
            unique=True,
        ),
        CheckConstraint("length(trim(regime)) > 0", name="regime_not_blank"),
        CheckConstraint("length(trim(number)) > 0", name="number_not_blank"),
        CheckConstraint("length(trim(authority)) > 0", name="authority_not_blank"),
        CheckConstraint("kind <> 'general' OR general_name IS NOT NULL", name="general_named"),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
            name="validity_order",
        ),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("value_cap IS NULL OR value_cap > 0", name="value_cap_positive"),
        CheckConstraint("quantity_cap IS NULL OR quantity_cap > 0", name="quantity_cap_positive"),
        # A value cap and a value drawn are amounts: they need the currency.
        CheckConstraint(
            "currency IS NOT NULL OR (value_cap IS NULL AND value_used = 0)",
            name="value_has_currency",
        ),
        CheckConstraint(
            "quantity_unit IS NOT NULL OR (quantity_cap IS NULL AND quantity_used = 0)",
            name="quantity_has_unit",
        ),
        CheckConstraint("value_used >= 0", name="value_used_not_negative"),
        CheckConstraint("quantity_used >= 0", name="quantity_used_not_negative"),
        # ISO alpha-2 codes, no NULL elements (array_to_string writes a NULL as '*').
        CheckConstraint(
            "array_to_string(countries, ',', '*') ~ '^([A-Z]{2}(,[A-Z]{2})*)?$'",
            name="countries_format",
        ),
        CheckConstraint("jsonb_typeof(end_users) = 'array'", name="end_users_array"),
        CheckConstraint("jsonb_typeof(items) = 'array'", name="items_array"),
        Index("ix_export_licences_entity", "tenant_id", "entity_id", "regime"),
        Index(
            "ix_export_licences_valid_to",
            "tenant_id",
            "valid_to",
            postgresql_where=text("valid_to IS NOT NULL AND archived_at IS NULL"),
        ),
    )

    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"), index=True
    )
    regime: Mapped[str] = mapped_column(String(24))
    # The issuing authority, as the licence names it ("BIS", "DGFT", "ECJU").
    authority: Mapped[str] = mapped_column(String(120))
    number: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    # A general licence's name from the regime's `general_licences` ("OGEL Dual-Use Items").
    general_name: Mapped[str | None] = mapped_column(String(64), default=None)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    currency: Mapped[str | None] = mapped_column(CHAR(3), default=None)
    value_cap: Mapped[Decimal | None] = mapped_column(default=None)
    quantity_cap: Mapped[Decimal | None] = mapped_column(default=None)
    # UN/ECE Rec 20 unit of the quantity cap (KGM, C62...).
    quantity_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    value_used: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    quantity_used: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    # Permitted destinations, ISO alpha-2; empty: the licence names none.
    countries: Mapped[list[str]] = mapped_column(
        ARRAY(String(2)), default=list, server_default=text("'{}'")
    )
    # [{"name": "...", "country": "DE", "party_id": null | "<uuid>"}]
    end_users: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # [{"code": "5A002", "product_id": null | "<uuid>"}]
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # The licence itself, as a stored document.
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None, index=True
    )


class ExportLicenceDrawdown(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """What a shipment (line) used of a licence. Never edited: a mistake is reversed
    (`reversed_at`) and drawn again."""

    __tablename__ = "export_licence_drawdowns"
    __table_args__ = (
        CheckConstraint("quantity IS NOT NULL OR value IS NOT NULL", name="draws_something"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        CheckConstraint("value IS NULL OR value > 0", name="value_positive"),
        CheckConstraint("(value IS NULL) = (currency IS NULL)", name="value_has_currency"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("source IN ('clearance', 'manual')", name="source_known"),
        # A give-back by hand (#510) always marks the row reversed.
        CheckConstraint(
            "reversal_reason IS NULL OR reversed_at IS NOT NULL", name="reason_needs_reversal"
        ),
        Index("ix_export_licence_drawdowns_licence", "tenant_id", "licence_id", "created_at"),
    )

    licence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("export_licences.id", ondelete="RESTRICT"), index=True
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )
    shipment_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="RESTRICT"), default=None, index=True
    )
    # In the licence's quantity unit.
    quantity: Mapped[Decimal | None] = mapped_column(default=None)
    value: Mapped[Decimal | None] = mapped_column(default=None)
    currency: Mapped[str | None] = mapped_column(CHAR(3), default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    # Who wrote it (`DrawdownSource`): the clearance hook gives back only its own rows (ADR 0455).
    source: Mapped[str] = mapped_column(
        String(16),
        default=DrawdownSource.MANUAL.value,
        server_default=DrawdownSource.MANUAL.value,
    )
    # A give-back by hand (#510): who gave it back and why (null when the hook reversed it).
    reversed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Why it was recorded by hand (#510; null for the hook's rows).
    note: Mapped[str | None] = mapped_column(Text, default=None)


class EndUserStatement(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base
):
    """A signed end-user statement from a party, stored as a document, with the licence it
    supports (None: kept on file before a licence is linked)."""

    __tablename__ = "end_user_statements"
    __table_args__ = (
        CheckConstraint(
            "signed_on IS NULL OR valid_to IS NULL OR valid_to >= signed_on",
            name="validity_order",
        ),
    )

    licence_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("export_licences.id", ondelete="RESTRICT"), default=None, index=True
    )
    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    signed_on: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)


# --- #116 export-control checks (ADR 0284)
class ExportControlDecision(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """A person's decision for one sales-order line under one regime: no licence needed (with the
    reason), or the licence that covers it; for a product not on the list, the catch-all answers
    (military end use, WMD concern, sanctioned end user), and an owner-level override when one is
    "yes". It holds for the product and code it was made for: a changed product or classification
    needs a new decision. Never decided automatically (migration 0582)."""

    __tablename__ = "export_control_decisions"
    __table_args__ = (
        Index(
            "uq_export_control_decisions_line_regime",
            "tenant_id",
            "sales_order_line_id",
            "regime",
            unique=True,
        ),
        CheckConstraint("length(trim(regime)) > 0", name="regime_not_blank"),
        CheckConstraint("code IS NULL OR length(trim(code)) > 0", name="code_not_blank"),
        CheckConstraint("licence_id IS NULL OR licence_required", name="licence_when_required"),
        CheckConstraint("reason IS NULL OR length(trim(reason)) > 0", name="reason_not_blank"),
        CheckConstraint(
            "catch_all IS NULL OR jsonb_typeof(catch_all) = 'object'", name="catch_all_object"
        ),
        CheckConstraint(
            "(overridden_by IS NULL) = (overridden_at IS NULL)", name="override_complete"
        ),
        Index("ix_export_control_decisions_order", "tenant_id", "sales_order_id"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT")
    )
    # A draft's lines are replaced on edit: the decision goes with its line.
    sales_order_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="CASCADE"), index=True
    )
    regime: Mapped[str] = mapped_column(String(24))
    # The product and its classification code (None: not listed) when the decision was made.
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str | None] = mapped_column(String(32), default=None)
    licence_required: Mapped[bool] = mapped_column()
    licence_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("export_licences.id", ondelete="RESTRICT"), default=None, index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # {"military_end_use": false, "wmd_concern": false, "sanctioned_end_user": false}
    catch_all: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime] = mapped_column()
    # Who let a "yes" catch-all answer go ahead (`approvals:decide`, with the reason).
    overridden_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    overridden_at: Mapped[datetime | None] = mapped_column(default=None)


# --- end #116
