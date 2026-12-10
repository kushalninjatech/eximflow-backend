"""Value sets for customs: broker jobs, checklist review and declarations (phase C4, ADR 0098).

Pure data; every value set here is mirrored by a CHECK constraint in migration 0054 (ADR 0006).
Nothing jurisdiction-specific: declaration types, their fields and their event kinds come from the
country packs (`app/packs/customs.py`); the core knows only the generic effects below.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

# A broker's draft of the declaration, sent for the exporter's review (India: the CHA checklist).
CHECKLIST_DOCUMENT_TYPE: Final = "CUSTOMS_CHECKLIST"


class ChecklistStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    RETURNED = "returned"  # sent back to the broker with corrections
    SUPERSEDED = "superseded"  # a newer version arrived before this one was decided


DECIDED_CHECKLIST_STATUSES: Final = frozenset({ChecklistStatus.APPROVED, ChecklistStatus.RETURNED})


class ChecklistDecision(StrEnum):
    APPROVE = "approve"
    RETURN = "return"


class DocumentSentVia(StrEnum):
    EMAIL = "email"
    COURIER = "courier"
    HAND = "hand"
    PORTAL = "portal"
    OTHER = "other"


class CustomsDeclarationStatus(StrEnum):
    DRAFT = "draft"  # recorded before the number is known
    FILED = "filed"  # number and date recorded
    CLEARED = "cleared"  # the authority released the goods (IN: LEO / out of charge)
    COMPLETED = "completed"  # the goods left (IN: EGM filed)
    CANCELLED = "cancelled"


LIVE_DECLARATION_STATUSES: Final = frozenset(
    {
        CustomsDeclarationStatus.FILED,
        CustomsDeclarationStatus.CLEARED,
        CustomsDeclarationStatus.COMPLETED,
    }
)
CLEARED_DECLARATION_STATUSES: Final = frozenset(
    {CustomsDeclarationStatus.CLEARED, CustomsDeclarationStatus.COMPLETED}
)


class CustomsEffect(StrEnum):
    """What a pack's event kind means to the core (the regulatory track reads `cleared`)."""

    CLEARED = "cleared"
    EXITED = "exited"
    AMENDED = "amended"


class DeclarationTransition(StrEnum):
    CANCELLED = "cancelled"


class FieldKind(StrEnum):
    """Kinds of pack-defined declaration fields (`data` and line `data`)."""

    TEXT = "text"
    BOOL = "bool"
    DATE = "date"
    DECIMAL = "decimal"
    CHOICE = "choice"


# --- #647 checklist check (ADR 0720): the broker's checklist compared field by field


class CheckResult(StrEnum):
    MATCH = "match"
    BLOCKING = "blocking"
    CHECK = "check"  # worth a check
    NOT_READ = "not_read"  # we have a value, the checklist has none
    NO_REFERENCE = "no_reference"  # the checklist has a value, we have nothing to compare with


DECIDABLE_RESULTS: Final = frozenset({CheckResult.BLOCKING, CheckResult.CHECK})


class RoundStatus(StrEnum):
    """A finding against the previous checklist version's finding on the same field."""

    FIXED = "fixed"
    STILL_OPEN = "still_open"
    CHANGED_UNASKED = "changed_unasked"


class FindingDecision(StrEnum):
    ASK_BROKER = "ask_broker"
    BROKER_RIGHT = "broker_right"
    DISMISSED = "dismissed"
