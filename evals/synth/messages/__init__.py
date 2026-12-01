"""Synthetic email and WhatsApp threads for the Smart inbox golden set (BUILD_PROMPT §9.1).

`generate()` returns a deterministic `SynthWorld`: master data (parties, contacts, products,
shipments, sales orders) and labelled messages — intents, link targets, hold expectations —
including forwarded chains, Hinglish and Arabic phrases, voice-note transcripts, phishing and
look-alike senders, and prompt-injection attempts. Every name, domain and number is invented.
"""

from evals.synth.messages.generator import generate
from evals.synth.messages.model import (
    MessageLabels,
    SynthAttachment,
    SynthContact,
    SynthMessage,
    SynthOrder,
    SynthParty,
    SynthProduct,
    SynthShipment,
    SynthWorld,
)

__all__ = [
    "MessageLabels",
    "SynthAttachment",
    "SynthContact",
    "SynthMessage",
    "SynthOrder",
    "SynthParty",
    "SynthProduct",
    "SynthShipment",
    "SynthWorld",
    "generate",
]
