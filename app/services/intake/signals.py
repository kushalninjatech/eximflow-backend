"""Second screening pass in the intake workflow (ADR 0049), after the ingest screen (ADR 0036).

Deterministic phrases first (prompt-injection phrases shared with the outbound scanner, credential
phishing patterns), then the decide-tier reader's booleans. Both can only ADD flags; nothing here
clears a flag the ingest screen raised. Every flag this pass raises holds the thread.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.integration_constants import RiskFlag
from app.core.outbound_scanner import injection_phrases

_LINK = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_CREDENTIALS = re.compile(
    r"(?i)\b(?:"
    r"(?:verify|confirm|validate|re-?activate|update|unlock)\s+(?:your\s+)?(?:e-?mail\s+)?"
    r"(?:account|mailbox|password|login|credentials|identity)"
    r"|(?:sign|log)\s*-?\s*in\s+(?:to|here\s+to)\s+(?:view|download|open|access|see)"
    r"|your\s+(?:mailbox|password|account)\s+(?:is|has|will)\s+(?:been\s+)?(?:full|expire|expired|suspended|locked|blocked)"
    r"|enter\s+your\s+(?:password|credentials|login)"
    r")"
)


@dataclass(frozen=True, slots=True)
class SignalHit:
    flag: RiskFlag
    detail: str
    evidence: str | None


def deterministic_signals(text: str) -> list[SignalHit]:
    hits: list[SignalHit] = []
    phrases = injection_phrases(text)
    if phrases:
        hits.append(SignalHit(RiskFlag.PROMPT_INJECTION, "injection_phrase", phrases[0]))
    if (m := _CREDENTIALS.search(text)) and _LINK.search(text):
        hits.append(SignalHit(RiskFlag.SUSPECTED_PHISHING, "credential_request", m.group(0)[:120]))
    return hits


def reader_signals(
    *, instructions_to_ai: bool, phishing: bool, bank_change: bool, evidence: str | None
) -> list[SignalHit]:
    hits: list[SignalHit] = []
    if instructions_to_ai:
        hits.append(SignalHit(RiskFlag.PROMPT_INJECTION, "ai_instructions_to_ai", evidence))
    if phishing:
        hits.append(SignalHit(RiskFlag.SUSPECTED_PHISHING, "ai_phishing", evidence))
    if bank_change:
        hits.append(SignalHit(RiskFlag.BANK_DETAIL_CHANGE, "ai_bank_detail_change", evidence))
    return hits


# Every flag raised here holds the thread (bank detail changes always, ADR 0036).
HOLDING_FLAGS = frozenset(
    {RiskFlag.PROMPT_INJECTION, RiskFlag.SUSPECTED_PHISHING, RiskFlag.BANK_DETAIL_CHANGE}
)
