"""Document checks: the tenant's check rules, each run, and the discrepancies found."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.rules_constants import (
    CheckOperator,
    CheckRunTrigger,
    DiscrepancyStatus,
    RuleOrigin,
    Severity,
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


class CheckRule(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "check_rules"
    __table_args__ = (
        enum_check("operator", CheckOperator),
        enum_check("severity", Severity),
        enum_check("origin", RuleOrigin),
        UniqueConstraint("tenant_id", "rule_key", name="uq_check_rules_tenant_key"),
        CheckConstraint("cardinality(sources) >= 1", name="has_sources"),
        CheckConstraint("jsonb_typeof(params) = 'object'", name="params_object"),
    )

    rule_key: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    field_key: Mapped[str] = mapped_column(String(80))
    # Source types in reference order: the first with a value is what the others must match.
    sources: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    operator: Mapped[str] = mapped_column(String(24))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    only_when_lc: Mapped[bool] = mapped_column(default=False)
    severity: Mapped[str] = mapped_column(String(16), default=Severity.BLOCKING)
    reference: Mapped[str | None] = mapped_column(String(200), default=None)
    is_active: Mapped[bool] = mapped_column(default=True)
    origin: Mapped[str] = mapped_column(String(16), default=RuleOrigin.CUSTOM)


class CheckRun(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "check_runs"
    __table_args__ = (
        enum_check("trigger", CheckRunTrigger),
        CheckConstraint("rules_source IN ('tenant', 'starter')", name="rules_source_valid"),
        Index("ix_check_runs_shipment", "shipment_id", "created_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    lc_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="SET NULL"), default=None
    )
    trigger: Mapped[str] = mapped_column(String(24), default=CheckRunTrigger.MANUAL)
    as_of: Mapped[date]
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    rules_source: Mapped[str] = mapped_column(String(16))
    rules_evaluated: Mapped[int] = mapped_column(default=0)
    blocking_count: Mapped[int] = mapped_column(default=0)
    warning_count: Mapped[int] = mapped_column(default=0)
    info_count: Mapped[int] = mapped_column(default=0)
    # The field matrix as checked, so a finding can always be traced to its inputs.
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    input_sha256: Mapped[str] = mapped_column(String(64))


class Discrepancy(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One issue on one shipment, identified by its fingerprint across re-runs."""

    __tablename__ = "discrepancies"
    __table_args__ = (
        enum_check("severity", Severity),
        enum_check("status", DiscrepancyStatus),
        UniqueConstraint(
            "tenant_id", "shipment_id", "fingerprint", name="uq_discrepancies_shipment_fingerprint"
        ),
        CheckConstraint("jsonb_typeof(sources) = 'array'", name="sources_array"),
        CheckConstraint(
            "(status IN ('accepted', 'dismissed')) = (resolved_by IS NOT NULL)",
            name="decided_has_person",
        ),
        Index("ix_discrepancies_shipment_status", "shipment_id", "status"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    check_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("check_runs.id", ondelete="CASCADE"), index=True
    )
    last_check_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("check_runs.id", ondelete="CASCADE")
    )
    check_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("check_rules.id", ondelete="SET NULL"), default=None
    )
    rule_key: Mapped[str] = mapped_column(String(100))
    rule_name: Mapped[str] = mapped_column(String(200))
    field_key: Mapped[str] = mapped_column(String(80))
    operator: Mapped[str] = mapped_column(String(24))
    severity: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str | None] = mapped_column(String(200), default=None)
    subject_source: Mapped[str | None] = mapped_column(String(80), default=None)
    # The document the finding is about (the subject source's document), when known.
    subject_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None, index=True
    )
    # [{source, document_id, value, evidence_ref, role}]
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    explanation: Mapped[str] = mapped_column(Text)
    suggested_fix: Mapped[str | None] = mapped_column(Text, default=None)
    fingerprint: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default=DiscrepancyStatus.OPEN)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    resolution_note: Mapped[str | None] = mapped_column(Text, default=None)
