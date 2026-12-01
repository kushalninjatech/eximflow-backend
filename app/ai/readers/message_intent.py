"""Sample reader: why was this inbound message sent? (Smart inbox triage, BUILD_PROMPT §8.1)."""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader, UntrustedText
from app.ai.schemas.message_intent import MessageIntent


class MessageIntentReader(Reader[MessageIntent]):
    task: ClassVar[str] = "message_intent"
    output_type = MessageIntent


def evidence_found(output: MessageIntent, source: UntrustedText) -> float:
    """Share of evidence quotes that occur verbatim in the message (deterministic evidence check,
    hard rule 5). 0.0 when the model quoted nothing."""
    if not output.evidence:
        return 0.0
    haystack = " ".join(source.text.split()).casefold()
    hits = sum(1 for q in output.evidence if " ".join(q.split()).casefold() in haystack)
    return hits / len(output.evidence)
