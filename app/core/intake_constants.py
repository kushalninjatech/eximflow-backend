"""Value sets for the Smart inbox workflow (IntakeGraph) and the Orders "AI analysis".

Lowest layer: imports nothing from the app. Every enum stored in a column is mirrored by a CHECK
constraint in migration 0023 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class IntakeIntent(StrEnum):
    """Why an inbound message was sent (BUILD_PROMPT §8.1 step 3)."""

    RFQ = "rfq"
    PURCHASE_ORDER = "purchase_order"
    BOOKING_CONFIRMATION = "booking_confirmation"
    BL_DRAFT = "bl_draft"
    CERTIFICATE = "certificate"
    PAYMENT_ADVICE = "payment_advice"
    QUERY = "query"
    COMMITMENT = "commitment"  # a promise: "will send the BL draft by 6 pm"
    COMPLAINT = "complaint"
    OTHER = "other"


class AnalysisStatus(StrEnum):
    """Outcome of one IntakeGraph run for one message."""

    COMPLETED = "completed"
    # The AI gave no valid output (malformed, refused, disagreed): a person reads the message.
    NEEDS_REVIEW = "needs_review"
    # Nothing could be asked (providers down, budget): the run is re-queued.
    DEFERRED = "deferred"
    # The thread is held by the security screen: analysis is shown, nothing is proposed.
    HELD = "held"


class LinkDecision(StrEnum):
    AUTO_LINKED = "auto_linked"
    NEEDS_LINKING = "needs_linking"
    ALREADY_LINKED = "already_linked"  # a person (or an earlier run) linked the thread
    NOT_LINKED_HELD = "not_linked_held"  # never auto-link a held thread


class LinkTargetType(StrEnum):
    SHIPMENT = "shipment"
    SALES_ORDER = "sales_order"


class CommitmentStatus(StrEnum):
    OPEN = "open"
    FULFILLED = "fulfilled"
    # The promised time passed without it; a follow-up draft is waiting in Approvals.
    FOLLOW_UP_PROPOSED = "follow_up_proposed"
    # Overdue on a held thread, or no contact to write to: a person decides.
    OVERDUE = "overdue"
    CANCELLED = "cancelled"


# Not kept yet: a later inbound message (with a file, when one was promised) fulfils these.
PENDING_COMMITMENTS: Final = frozenset(
    {CommitmentStatus.OPEN, CommitmentStatus.FOLLOW_UP_PROPOSED, CommitmentStatus.OVERDUE}
)


class RequirementAnalysisStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    DEFERRED = "deferred"


class MatchMethod(StrEnum):
    """How a requested product was matched to the catalogue."""

    EXACT = "exact"  # SKU, HS code or name equality on stored attributes
    SEMANTIC = "semantic"  # embedding search in the `products` collection
    NONE = "none"


class TermDeviationKind(StrEnum):
    PAYMENT_DAYS = "payment_days"
    PAYMENT_METHOD = "payment_method"
    INCOTERM = "incoterm"
    CURRENCY = "currency"
    CREDIT_LIMIT = "credit_limit"


class SuggestedActionKind(StrEnum):
    ACKNOWLEDGE = "acknowledge"
    CLARIFY = "clarify"
    QUOTATION = "quotation"
    FOLLOW_UP = "follow_up"
    REPLY = "reply"
    REVIEW_ATTACHMENTS = "review_attachments"
    LINK = "link"
    # A bank advice: read it into a suggested payment (finance records it; ADR 0063).
    RECORD_PAYMENT = "record_payment"


# Timer kinds (ADR 0022 registry) owned by this module.
COMMITMENT_CHECK_TIMER: Final = "intake.commitment_check"
PRODUCT_INDEX_TIMER: Final = "products.index"

# Celery task names.
INTAKE_TASK: Final = "eximflow.intake.run"

WORKFLOW: Final = "intake"
REQUIREMENT_WORKFLOW: Final = "requirement_analysis"
