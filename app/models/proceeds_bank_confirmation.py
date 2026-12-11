"""The bank's own view of an export shipping bill (#884, RLS-01): a person records "bank shows
open" or "bank shows closed" with the date they checked and a note (IN: the AD bank's EDPMS).

One current confirmation per shipping bill, versioned and replaced in place (`If-Match`); its
history is the audit log. Never deleted. `entity_id` is the declaration's (ADR 0130; the
`trg_proceeds_bank_confirmations_entity` trigger fills it when an insert gives none)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.export_proceeds_constants import BankProceedsStatus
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


class ProceedsBankConfirmation(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "proceeds_bank_confirmations"
    __table_args__ = (
        Index(
            "uq_proceeds_bank_confirmations_declaration",
            "tenant_id",
            "customs_declaration_id",
            unique=True,
        ),
        enum_check("bank_status", BankProceedsStatus),
    )

    customs_declaration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT")
    )
    bank_status: Mapped[str] = mapped_column(String(8))
    confirmed_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500), default=None)
