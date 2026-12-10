"""#108 AG3 wave base (ADR 0463): voice notes, translation, phone-approval risk flags

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import (
    AI_FEATURE_DESCRIPTIONS,
    AI_FEATURE_MANUAL,
    AI_FEATURE_NAMES,
    SCAN_FINDING_LABELS,
)

AI_FEATURE_NAMES.update({"voice_notes": "Voice notes", "translation": "Translation"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "voice_notes": (
            "Turns voice notes into text and suggests tasks, notes and replies for you to confirm."
        ),
        "translation": (
            "Drafts messages in the recipient's language, with an English back-translation for "
            "you to check."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "voice_notes": "Type the note yourself.",
        "translation": (
            "Use a message template written in their language, or write the message yourself."
        ),
    }
)
SCAN_FINDING_LABELS.update(
    {
        "voice_origin": "Drafted from a voice note: check what was understood",
        "translated": "Translated automatically: check the English back-translation",
    }
)
