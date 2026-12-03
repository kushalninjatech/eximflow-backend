"""Which e-invoicing schemes a legal entity says it is in scope of (SET-04)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class EntityEInvoiceScope(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """One answer per (entity, scheme code). The tenant states it: EximFlow can't know a
    tenant's turnover. No row is not the same as in scope."""

    __tablename__ = "entity_e_invoice_scopes"
    __table_args__ = (
        Index(
            "uq_entity_e_invoice_scopes_scheme",
            "tenant_id",
            "entity_id",
            "scheme_code",
            unique=True,
        ),
    )

    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"), index=True
    )
    scheme_code: Mapped[str] = mapped_column(String(32))
    in_scope: Mapped[bool]
    since: Mapped[date | None] = mapped_column(default=None)
    basis: Mapped[str | None] = mapped_column(String(300), default=None)
