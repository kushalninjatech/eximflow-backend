"""Approvals, autonomy policies and feedback (BUILD_PROMPT §10, ADR 0026).

An approval holds the exact payload a person approves; recipients are party/contact ids from
master data, never free-text addresses. An automatic ("done for you") action is recorded as an
approval decided by a policy (`autonomy_policy_id`, no `decided_by`), so every outbox item traces
back to a person's decision or to the policy that allowed it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.approval_constants import (
    APPROVAL_AUTOMATIONS,
    APPROVAL_CHANNELS,
    NEVER_AUTOMATIC,
    SENSITIVE_RECIPIENT_CLASSES,
    ActionType,
    ApprovalRoute,
    ApprovalStatus,
    AutomationKey,
    AutonomyLevel,
    DecidedVia,
    FeedbackKind,
    RecipientClass,
    RejectReasonCode,
    RouteReason,
)
from app.core.provenance import ContentProvenance, Provenance
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

# subject_type -> table for approvals whose subject has a foreign key (ADR 0040).
TYPED_SUBJECTS: dict[str, str] = {
    "shipment": "shipments",
    "document": "documents",
    "discrepancy": "discrepancies",
    "quotation": "quotations",
    "sales_order": "sales_orders",
    "purchase_order": "purchase_orders",
}


def _typed_subject(subject_type: str, table: str) -> Mapped[uuid.UUID | None]:
    return mapped_column(
        Uuid(),
        Computed(f"CASE WHEN subject_type = '{subject_type}' THEN subject_id END", persisted=True),
        ForeignKey(f"{table}.id", ondelete="RESTRICT"),
        nullable=True,
    )


def _quoted(values: frozenset[ActionType] | frozenset[RecipientClass]) -> str:
    return ", ".join(f"'{v.value}'" for v in sorted(values))


class Approval(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "approvals"
    __table_args__ = (
        # Lookups and FK checks by subject_shipment_id (M12 load test, migration 0031).
        Index(
            "ix_approvals_subject_shipment_id",
            "subject_shipment_id",
            postgresql_where=text("subject_shipment_id IS NOT NULL"),
        ),
        UniqueConstraint("tenant_id", "dedupe_key"),
        enum_check("status", ApprovalStatus),
        enum_check("action_type", ActionType),
        # The automations, plus `manual` for a message a person sent themselves (ADR 0096).
        CheckConstraint(
            "automation IN (" + ", ".join(f"'{a}'" for a in APPROVAL_AUTOMATIONS) + ")",
            name="automation_valid",
        ),
        CheckConstraint(
            "channel IS NULL OR channel IN ("
            + ", ".join(f"'{c}'" for c in APPROVAL_CHANNELS)
            + ")",
            name="channel_valid",
        ),
        enum_check("recipient_class", RecipientClass, nullable=True),
        enum_check("route", ApprovalRoute),
        enum_check("route_reason", RouteReason),
        CheckConstraint(
            "(money_amount IS NULL) = (money_currency IS NULL)", name="money_has_currency"
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        # Defence in depth for CLAUDE.md rule 2: an approval decided by a policy (no person) can
        # never be a NEVER_AUTOMATIC action, a sensitive recipient or a first contact.
        CheckConstraint(
            "autonomy_policy_id IS NULL OR ("
            f"action_type NOT IN ({_quoted(NEVER_AUTOMATIC)})"
            f" AND (recipient_class IS NULL OR recipient_class NOT IN"
            f" ({_quoted(SENSITIVE_RECIPIENT_CLASSES)}))"
            " AND NOT first_contact)",
            name="auto_only_when_allowed",
        ),
        Index("ix_approvals_queue", "tenant_id", "status", "created_at"),
        Index("ix_approvals_subject", "tenant_id", "subject_type", "subject_id"),
        Index("ix_approvals_automation", "tenant_id", "automation", "created_at"),
        Index(
            "ix_approvals_desk_case_id",
            "desk_case_id",
            postgresql_where=text("desk_case_id IS NOT NULL"),
        ),
        CheckConstraint(
            "desk_turn_id IS NULL OR desk_case_id IS NOT NULL", name="desk_turn_has_case"
        ),
        # Earned autonomy v2 (ADR 0213, migration 0122).
        enum_check("trigger_provenance", Provenance, nullable=True),
        enum_check("content_provenance", ContentProvenance, nullable=True),
        enum_check("reject_reason_code", RejectReasonCode, nullable=True),
        enum_check("decided_via", DecidedVia, nullable=True),
    )

    automation: Mapped[str] = mapped_column(String(32))
    action_type: Mapped[str] = mapped_column(String(48))
    summary: Mapped[str] = mapped_column(String(300))
    subject_type: Mapped[str | None] = mapped_column(String(64), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Typed views of (subject_type, subject_id), generated by Postgres, so a typed subject must
    # exist and can't be deleted while an approval points at it (ADR 0040).
    subject_shipment_id: Mapped[uuid.UUID | None] = _typed_subject("shipment", "shipments")
    subject_document_id: Mapped[uuid.UUID | None] = _typed_subject("document", "documents")
    subject_discrepancy_id: Mapped[uuid.UUID | None] = _typed_subject(
        "discrepancy", "discrepancies"
    )
    subject_quotation_id: Mapped[uuid.UUID | None] = _typed_subject("quotation", "quotations")
    subject_sales_order_id: Mapped[uuid.UUID | None] = _typed_subject("sales_order", "sales_orders")
    subject_purchase_order_id: Mapped[uuid.UUID | None] = _typed_subject(
        "purchase_order", "purchase_orders"
    )
    # Target: a channel + master-data recipients (messages), or an internal/external system.
    channel: Mapped[str | None] = mapped_column(String(16), default=None)
    recipient_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    recipient_contact_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    recipient_class: Mapped[str | None] = mapped_column(String(32), default=None)
    first_contact: Mapped[bool] = mapped_column(default=False)
    target_system: Mapped[str | None] = mapped_column(String(64), default=None)
    # The exact thing that will happen (message subject/body/attachment ids, document id...).
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # {"trigger": ..., "reasoning": ..., "if_approved": ...} as shown in the UI.
    reasoning: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    risk_flags: Mapped[list[str]] = mapped_column(ARRAY(String(48)), default=list)
    # Outbound content scanner findings (masked excerpts).
    scan_findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Untrusted inbound text the draft relates to, kept (truncated) so edits are re-scanned.
    inbound_excerpts: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    money_amount: Mapped[Decimal | None] = mapped_column(default=None)
    money_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    route: Mapped[str] = mapped_column(String(24))
    route_reason: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default=ApprovalStatus.PENDING)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    autonomy_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("autonomy_policies.id", ondelete="RESTRICT"), default=None
    )
    # The payload actually sent (after edits), and the structured diff of the edits.
    final_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    edit_diff: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    reject_reason: Mapped[str | None] = mapped_column(Text, default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    outbox_item_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Callers (workflow runs) pass one so a retried run never proposes twice.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)
    # Proposed by a desk (ADR 0211): its case, and the turn (`desk_turns` is partitioned, so the
    # turn id carries no foreign key).
    desk_case_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("desk_cases.id", ondelete="RESTRICT"), default=None
    )
    desk_turn_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The legal entity of the record it is about (ADR 0130 §3, #631), filled when it is
    # proposed; NULL belongs to no entity (rules, memory, settings) and every member sees it.
    # Not `EntityScopedMixin`: that is NOT NULL and its trigger would put workspace-level
    # approvals in the default entity. Members limited to entities are filtered in
    # `app.models.entity_links`.
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("legal_entities.id", ondelete="RESTRICT"), index=True, default=None
    )
    # Where it came from (ADR 0213): the least trusted provenance of the facts that triggered it,
    # and who chose the words. NULL on approvals from before migration 0122 or from callers that
    # didn't say (routed to a person: unknown is untrusted).
    trigger_provenance: Mapped[str | None] = mapped_column(String(32), default=None)
    content_provenance: Mapped[str | None] = mapped_column(String(40), default=None)
    # Why a person rejected it (optional for people; the critical codes block a gate).
    reject_reason_code: Mapped[str | None] = mapped_column(String(32), default=None)
    # Where a person decided it, when the channel says (web, app, WhatsApp, MCP).
    decided_via: Mapped[str | None] = mapped_column(String(16), default=None)


class AutonomyPolicy(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """How much an automation may do on its own, for one exact action type and recipient class.

    The row also carries the earned-autonomy stats used to SUGGEST level changes.
    """

    __tablename__ = "autonomy_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "automation", "action_type", "recipient_class"),
        enum_check("automation", AutomationKey),
        enum_check("action_type", ActionType),
        enum_check("recipient_class", RecipientClass),
        enum_check("level", AutonomyLevel),
        CheckConstraint(
            "confidence_threshold IS NULL OR "
            "(confidence_threshold >= 0 AND confidence_threshold <= 1)",
            name="threshold_range",
        ),
        # No policy can make a NEVER_AUTOMATIC action or a sensitive recipient automatic.
        CheckConstraint(
            "level = 'always_ask' OR ("
            f"action_type NOT IN ({_quoted(NEVER_AUTOMATIC)})"
            f" AND recipient_class NOT IN ({_quoted(SENSITIVE_RECIPIENT_CLASSES)}))",
            name="never_automatic",
        ),
        CheckConstraint(
            "consecutive_approved_as_is >= 0 AND approved_as_is_total >= 0"
            " AND edited_total >= 0 AND rejected_total >= 0",
            name="stats_non_negative",
        ),
        CheckConstraint(
            "max_auto_per_day IS NULL OR max_auto_per_day > 0", name="max_auto_per_day_positive"
        ),
    )

    automation: Mapped[str] = mapped_column(String(32))
    action_type: Mapped[str] = mapped_column(String(48))
    recipient_class: Mapped[str] = mapped_column(String(32))
    level: Mapped[str] = mapped_column(String(24), default=AutonomyLevel.ALWAYS_ASK)
    # {"channels": [...], "party_ids": [...], "max_amount": "...", "currency": "..."}
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence_threshold: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    consecutive_approved_as_is: Mapped[int] = mapped_column(default=0)
    approved_as_is_total: Mapped[int] = mapped_column(default=0)
    edited_total: Mapped[int] = mapped_column(default=0)
    rejected_total: Mapped[int] = mapped_column(default=0)
    last_rejection_at: Mapped[datetime | None] = mapped_column(default=None)
    last_decision_at: Mapped[datetime | None] = mapped_column(default=None)
    # At most this many automatic actions a day under this policy (ADR 0210 §5.1; enforced by
    # part 2 of ADR 0213). Set to the gate's cap when a level is raised without one.
    max_auto_per_day: Mapped[int | None] = mapped_column(default=None)
    # Lowered to always_ask without a person asking (`DemotionReason`).
    demoted_at: Mapped[datetime | None] = mapped_column(default=None)
    demoted_reason: Mapped[str | None] = mapped_column(String(32), default=None)


class Feedback(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A person's judgement on something the AI did: the learning signal (BUILD_PROMPT §11.3)."""

    __tablename__ = "feedback"
    __table_args__ = (
        enum_check("kind", FeedbackKind),
        Index("ix_feedback_subject", "tenant_id", "subject_type", "subject_id"),
        Index("ix_feedback_automation", "tenant_id", "automation", "action_type"),
        UniqueConstraint("field_correction_id"),
    )

    subject_type: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(24))
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    user_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    automation: Mapped[str | None] = mapped_column(String(32), default=None)
    action_type: Mapped[str | None] = mapped_column(String(48), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Document field feedback: the field-specific provenance row it mirrors (ADR 0042).
    field_correction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("field_corrections.id", ondelete="SET NULL"), default=None
    )
