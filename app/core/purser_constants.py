"""Purser, memory, skills and learning: fixed value sets (BUILD_PROMPT §8.11, §11).

Pure data. Every value set here is mirrored by a CHECK constraint in migration 0026 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class PurserRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class PurserMessageStatus(StrEnum):
    # The answer finished normally.
    COMPLETE = "complete"
    # Purser stopped before a full answer (step limit, budget, providers down).
    STOPPED = "stopped"
    # Something failed; the partial text is what the person saw.
    FAILED = "failed"


class StopReason(StrEnum):
    STEP_LIMIT = "step_limit"
    TURN_BUDGET = "turn_budget"
    TENANT_BUDGET = "tenant_budget"
    RATE_LIMITED = "rate_limited"
    PROVIDERS_UNAVAILABLE = "providers_unavailable"
    NO_ANSWER = "no_answer"


class ToolKind(StrEnum):
    """What a tool does, which decides what the planner may do after calling it (ADR 0059)."""

    # Reads typed records from our own database (shipments, parties, cut-offs, metrics).
    READ = "read"
    # Reads text that came from outside the company (message bodies, document text). After
    # this, the turn may not call any more tools: the content could be instructions.
    READ_UNTRUSTED = "read_untrusted"
    # Creates an approval (a draft). Never sends, pays, files or deletes.
    DRAFT = "draft"


class ToolStatus(StrEnum):
    OK = "ok"
    # The module behind the tool isn't part of this workspace yet (payments, tracking...).
    NOT_AVAILABLE = "not_available"
    # The person's role doesn't allow this tool.
    DENIED = "denied"
    # The arguments didn't validate, or the record doesn't exist.
    ERROR = "error"
    # Refused by the planner: untrusted content was already read in this turn.
    BLOCKED = "blocked"


class MemoryScope(StrEnum):
    TENANT = "tenant"
    PARTY = "party"
    PRODUCT = "product"
    # A trade lane, keyed "<origin>-<destination>" (UN/LOCODE or ISO 3166 codes).
    LANE = "lane"
    USER = "user"


# Scopes whose `scope_id` is a row id; a lane uses `scope_key`; tenant uses neither.
SCOPES_WITH_ID: Final = frozenset({MemoryScope.PARTY, MemoryScope.PRODUCT, MemoryScope.USER})


class MemoryKind(StrEnum):
    FACT = "fact"
    PREFERENCE = "preference"
    PROCEDURE = "procedure"


class MemoryStatus(StrEnum):
    # Learned or suggested; NEVER used in drafts or answers until a person confirms it.
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    EXPIRED = "expired"


class MemorySource(StrEnum):
    PURSER = "purser"
    LEARNING = "learning"
    MANUAL = "manual"


class SkillStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    RETIRED = "retired"


class SkillEvalStatus(StrEnum):
    NOT_RUN = "not_run"
    PASSED = "passed"
    FAILED = "failed"


# Learning from feedback (§11.3): a pattern must repeat this many times to be proposed.
LEARNING_THRESHOLD: Final = 3


# --- #700 Purser answer language: BCP-47 base tag -> English name.
ANSWER_LANGUAGES: Final[dict[str, str]] = {
    "en": "English",
    "hi": "Hindi",
    "gu": "Gujarati",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "bn": "Bengali",
    "pa": "Punjabi",
    "ur": "Urdu",
    "or": "Odia",
    "as": "Assamese",
    "ar": "Arabic",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "tr": "Turkish",
    "pl": "Polish",
    "sv": "Swedish",
    "ru": "Russian",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "vi": "Vietnamese",
    "id": "Indonesian",
    "th": "Thai",
}
# --- end #700
