"""One deterministic comparator per shadow job (ADR 0210 §6, ADR 0212)."""

from __future__ import annotations

from typing import Any, Final

from app.core.shadow import ShadowJob
from app.services.shadow.comparators.base import Comparator, Comparison, RunView
from app.services.shadow.comparators.document_reading import DocumentReadingComparator
from app.services.shadow.comparators.freight_quote_reading import FreightQuoteReadingComparator
from app.services.shadow.comparators.intake_intent import IntakeIntentComparator
from app.services.shadow.comparators.intake_linking import IntakeLinkingComparator
from app.services.shadow.comparators.messages import BuyerUpdatesComparator, FollowUpsComparator
from app.services.shadow.comparators.payment_matching import PaymentMatchingComparator
from app.services.shadow.comparators.voice_note_reading import (  # --- #127
    VoiceNoteReadingComparator,
)

COMPARATORS: Final[dict[ShadowJob, Comparator[Any]]] = {
    ShadowJob.DOCUMENT_READING: DocumentReadingComparator(),
    ShadowJob.INTAKE_LINKING: IntakeLinkingComparator(),
    ShadowJob.INTAKE_INTENT: IntakeIntentComparator(),
    ShadowJob.FOLLOW_UPS: FollowUpsComparator(),
    ShadowJob.PAYMENT_MATCHING: PaymentMatchingComparator(),
    ShadowJob.FREIGHT_QUOTE_READING: FreightQuoteReadingComparator(),
    ShadowJob.BUYER_UPDATES: BuyerUpdatesComparator(),
    ShadowJob.VOICE_NOTE_READING: VoiceNoteReadingComparator(),  # --- #127
}

__all__ = ["COMPARATORS", "Comparator", "Comparison", "RunView"]
