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


class DeclarationStatus(StrEnum):
    DRAFT = "draft"  # recorded before the number is known
    FILED = "filed"  # number and date recorded
    CLEARED = "cleared"  # the authority released the goods (IN: LEO / out of charge)
    COMPLETED = "completed"  # the goods left (IN: EGM filed)
    CANCELLED = "cancelled"


LIVE_DECLARATION_STATUSES: Final = frozenset(
    {
        DeclarationStatus.FILED,
        DeclarationStatus.CLEARED,
        DeclarationStatus.COMPLETED,
    }
)
CLEARED_DECLARATION_STATUSES: Final = frozenset(
    {DeclarationStatus.CLEARED, DeclarationStatus.COMPLETED}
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
