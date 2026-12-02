"""Per-tenant numbering series for human references (EXP-0418, PI/26-27/088, ...)."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import NumberingReset
from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class NumberingSeries(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "numbering_series"
    __table_args__ = (
        # The workspace series of a key, and each entity's own one (ADR 0130 §4).
        Index(
            "uq_numbering_series_workspace_key",
            "tenant_id",
            "key",
            unique=True,
            postgresql_where=text("entity_id IS NULL"),
        ),
        Index(
            "uq_numbering_series_entity_key",
            "tenant_id",
            "entity_id",
            "key",
            unique=True,
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        enum_check("reset", NumberingReset),
        CheckConstraint("next_value >= 1", name="next_value_positive"),
    )

    # What it numbers: shipment, rfq, quotation, proforma, sales_order, purchase_order, invoice...
    key: Mapped[str] = mapped_column(String(40))
    # Tokens: {seq:N} zero-padded sequence, {fy} e.g. 26-27, {yyyy}, {yy}.
    template: Mapped[str] = mapped_column(String(80))
    reset: Mapped[str] = mapped_column(String(16), default=NumberingReset.NEVER)
    # The period the current sequence belongs to (e.g. "26-27"); a new period restarts at 1.
    period_label: Mapped[str | None] = mapped_column(String(16), default=None)
    next_value: Mapped[int] = mapped_column(default=1)
    # An entity's own series (NULL: the workspace series, used by entities without their own).
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="CASCADE"), default=None
    )
