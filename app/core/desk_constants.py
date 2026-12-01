"""Desks (ADR 0210 §4, ADR 0211): the fixed value sets and limits of the desk runtime.

Pure data. Every value set here is mirrored by a CHECK constraint (migration 0120, ADR 0006).
User-facing names say "desk" and "AI", never "agent" (CLAUDE.md rule 7).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final


class DeskKey(StrEnum):
    """The four desks of ADR 0210 §4.1. A case is one desk on one record."""

    DOCUMENTATION = "documentation"
    LOGISTICS = "logistics"
    COLLECTIONS = "collections"
    SALES = "sales"


class DeskCaseStatus(StrEnum):
    ACTIVE = "active"
    # A person paused the AI on this record: no turn runs until they resume it.
    PAUSED = "paused"
    # Nothing left for the desk to do on this record (the record closed).
    CLOSED = "closed"


class DeskLinkRole(StrEnum):
    """Why a record is linked to a case. A change to any linked record wakes the case."""

    # The record the case is for.
    SUBJECT = "subject"
    # A related record (sales order, LC, invoice ...) whose changes matter to the desk.
    LINKED = "linked"
    # Another desk's record handed work to this case (`desk.handoff`, ADR 0210 §4.3).
    HANDOFF = "handoff"


class TurnTrigger(StrEnum):
    """What woke the case for this turn."""

    OPENED = "opened"
    EVENT = "event"
    TIMER = "timer"
    PERSON = "person"
    # A turn ended stale: re-planned at once from a fresh snapshot.
    REPLAN = "replan"
    HANDOFF = "handoff"


class TurnStatus(StrEnum):
    COMPLETED = "completed"
    # A record changed between the snapshot and the write: nothing was executed, re-planned.
    STALE = "stale"
    # The selector could not be asked (providers down, budget): retried later.
    DEFERRED = "deferred"
    FAILED = "failed"
    # Nothing ran (daily cap, paused or switched off while planning).
    SKIPPED = "skipped"
    # The selector answered something the runtime can't use (an unknown candidate, two candidates
    # for one item, a deferral past a deadline): nothing was executed; a person can look.
    NEEDS_REVIEW = "needs_review"


class Provenance(StrEnum):
    """Where a fact came from (ADR 0210 §4.2), most trusted first."""

    PERSON = "person"
    MASTER_DATA = "master_data"
    DETERMINISTIC = "deterministic"
    # Schema-validated carrier or bank data.
    EXTERNAL_SYSTEM = "external_system"
    # Typed output of a model over our own records.
    AI_TRUSTED_INPUT = "ai_trusted_input"
    # Typed output of a reader over email, WhatsApp, PDF, web or external-agent content.
    AI_UNTRUSTED_INPUT = "ai_untrusted_input"


# Most trusted first: `least_trusted` picks the latest of these.
PROVENANCE_ORDER: Final = tuple(Provenance)
# Provenances whose string facts may only be short codes, never prose (no outside free text).
CODED_PROVENANCES: Final = frozenset(
    {Provenance.EXTERNAL_SYSTEM, Provenance.AI_TRUSTED_INPUT, Provenance.AI_UNTRUSTED_INPUT}
)


class CandidateKind(StrEnum):
    START_JOB = "start_job"
    SUBMIT_COMMAND = "submit_command"
    PROPOSE_APPROVAL = "propose_approval"
    ASK_PERSON = "ask_person"
    WAIT = "wait"


class SelectionSource(StrEnum):
    # Every item had at most one candidate, the selector was unavailable or over budget: each
    # item's first candidate, in default order. No model was called.
    DEFAULT = "default"
    MODEL = "model"
    NONE = "none"


class SelectionReason(StrEnum):
    """Why the selector chose a candidate (a closed list: never free text)."""

    MOST_URGENT = "most_urgent"
    UNBLOCKS_OTHERS = "unblocks_others"
    WAITING_ON_PARTY = "waiting_on_party"
    ALREADY_REQUESTED = "already_requested"
    CHEAPEST_SAFE = "cheapest_safe"
    DEFAULT_ORDER = "default_order"
    OTHER = "other"


class CandidateOutcome(StrEnum):
    DONE = "done"
    # The gate made nothing new (a dedupe key already used, nothing changed).
    UNCHANGED = "unchanged"
    PROPOSED = "proposed"
    ENQUEUED = "enqueued"
    WAITING = "waiting"
    DEFERRED = "deferred"
    NOT_SELECTED = "not_selected"
    REFUSED = "refused"
    FAILED = "failed"
    # Executed, then undone with the rest of a stale turn.
    ROLLED_BACK = "rolled_back"


# One desk hands work to another (ADR 0210 §4.3): the event wakes (or opens) the target desk's
# case on the event's record. Desks never talk to each other through a model.
HANDOFF_EVENT: Final = "desk.handoff"
HANDOFF_COMMAND: Final = "desk.handoff"

# Timer kind that wakes a case (`app/services/desk_timers.py`) and the task that runs a turn.
DESK_WAKE_TIMER: Final = "desk.wake"
DESK_TURN_TASK: Final = "eximflow.desks.turn"
# Subject type of desk timers, audit rows and events.
DESK_CASE_SUBJECT: Final = "desk_case"

# Events on linked records are coalesced into one turn per case (ADR 0210 §8.6).
COALESCE_WINDOW: Final = timedelta(seconds=60)
# Turns that ran (anything but `skipped`) per case per UTC day.
MAX_TURNS_PER_DAY: Final = 12
# Selector spend per turn and default per case per calendar month (USD, ADR 0210 §8.2).
TURN_BUDGET_USD: Final = Decimal("0.10")
DEFAULT_CASE_BUDGET_USD: Final = Decimal("0.5000")
# A snapshot sent to the selector is capped at 8k tokens of typed facts (§8.7); ~4 chars a token.
SNAPSHOT_MAX_TOKENS: Final = 8_000
SNAPSHOT_MAX_CHARS: Final = SNAPSHOT_MAX_TOKENS * 4
# The selector's note (shown as "why"), and how many candidates one turn may offer it.
SELECTION_NOTE_MAX: Final = 500
MAX_CANDIDATES: Final = 60
MAX_ITEMS: Final = 40
# A stale turn is re-planned at once, at most this many times in one run.
MAX_REPLANS: Final = 2
# The single-flight lock outlives the longest turn (model timeout plus writes).
TURN_LOCK_TTL_S: Final = 300
