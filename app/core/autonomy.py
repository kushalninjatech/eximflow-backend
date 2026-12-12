"""Approval routing and earned autonomy — pure rules, no I/O (BUILD_PROMPT §10, CLAUDE.md rule 2).

`decide_route` is the only place that decides whether a proposed action may run without a person.
It fails closed: anything it does not positively recognise as allowed goes to Approvals.

Order of checks (first match wins):
1. the action type is NEVER_AUTOMATIC or person-only          -> require approval
2. first contact with this recipient                          -> require approval
3. a sensitive recipient class (government, new recipient)    -> require approval
4. any risk flag (scanner findings, intake fraud signals)      -> require approval
5. no policy, or a policy for a different action/class        -> require approval
6. the policy says always_ask                                 -> require approval
7. no autonomy gate for this action and recipient class, or
   none that allows the policy's level (ADR 0210 §5.1)        -> require approval
8. an untrusted (or unknown) trigger the action doesn't allow -> require approval (ADR 0213)
9. words not from our own template (or unknown)               -> require approval (ADR 0213)
10. the policy's conditions don't match this action           -> require approval
11. ask_if_unsure and confidence is missing or too low        -> require approval
12. otherwise                                                 -> automatic, with an undo window

The risk flags `provenance_flags` derives from stated provenance are answered by checks 8 and 9
with their own reasons, so a caller passes `decide_route` the flags it had before adding those
(a flag a caller raised itself, whatever its name, still routes to a person by check 4).

Provenance a caller doesn't state is unknown, and unknown is treated as untrusted: a proposal
that says nothing about where it came from or who worded it never gets an automatic route.
Whether a gate's *evidence* is met is checked when a person raises a level
(`PUT /automations/{key}/policy`, "allow similar"), not here.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.core.approval_constants import (
    LEVEL_LADDER,
    NEVER_AUTOMATIC,
    PERSON_ONLY,
    SENSITIVE_RECIPIENT_CLASSES,
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    FeedbackKind,
    RecipientClass,
    RiskFlag,
    RouteReason,
    action_spec,
)
from app.core.autonomy_gates import gate_allows
from app.core.constants import PartyRole
from app.core.provenance import AUTOMATIC_CONTENT, ContentProvenance, Provenance

# Used by ask_if_unsure when a policy sets no threshold of its own.
DEFAULT_CONFIDENCE_THRESHOLD = Decimal("0.90")
# Suggest raising a level after this many approvals in a row without edits.
DEFAULT_RAISE_AFTER = 20

# Condition keys a policy may use. Anything else makes the policy not match (fail closed).
CONDITION_KEYS = frozenset({"channels", "party_ids", "max_amount", "currency"})


@dataclass(frozen=True)
class ActionView:
    """What is being proposed, as far as routing cares."""

    automation: AutomationKey
    action_type: ActionType
    channel: str | None = None
    party_id: uuid.UUID | None = None
    money_amount: Decimal | None = None
    money_currency: str | None = None
    # Where it came from (ADR 0213). None: not stated, so treated as untrusted (fail closed).
    trigger_provenance: Provenance | None = None
    content_provenance: ContentProvenance | None = None


@dataclass(frozen=True)
class RecipientView:
    """Who it goes to, resolved from master data. Internal actions use `OTHER`."""

    recipient_class: RecipientClass
    first_contact: bool = False


@dataclass(frozen=True)
class PolicyView:
    automation: AutomationKey
    action_type: ActionType
    recipient_class: RecipientClass
    level: AutonomyLevel
    confidence_threshold: Decimal | None = None
    conditions: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class RouteDecision:
    route: ApprovalRoute
    reason: RouteReason

    @property
    def automatic(self) -> bool:
        return self.route is ApprovalRoute.AUTO_WITH_UNDO


def _ask(reason: RouteReason) -> RouteDecision:
    return RouteDecision(ApprovalRoute.REQUIRE_APPROVAL, reason)


def untrusted_trigger(action: ActionType, trigger: Provenance | None) -> bool:
    """A trigger this action may not act on without a person (ADR 0210 §5.2). An unstated trigger
    always is (fail closed, whatever the action); one read from outside the company is, unless
    the action allows an untrusted trigger."""
    if trigger is None:
        return True
    if trigger is not Provenance.AI_UNTRUSTED_INPUT:
        return False
    return not action_spec(action).tainted_trigger_allowed


def automatic_content(content: ContentProvenance | None) -> bool:
    """Whether these words may go out without a person in v1: only our own templates."""
    return content is not None and content in AUTOMATIC_CONTENT


def provenance_flags(
    action: ActionType, trigger: Provenance | None, content: ContentProvenance | None
) -> list[str]:
    """The risk flags an approval shows for where it came from, whatever its route. Only stated
    provenance raises a flag (unknown provenance still routes to a person, by its reason); a
    person's own words are not AI text."""
    flags: list[str] = []
    if trigger is Provenance.AI_UNTRUSTED_INPUT and untrusted_trigger(action, trigger):
        flags.append(RiskFlag.UNTRUSTED_TRIGGER.value)
    if content in (ContentProvenance.AI_TEXT, ContentProvenance.AI_TEXT_UNTRUSTED_CONTEXT):
        flags.append(RiskFlag.AI_FREE_TEXT.value)
    return flags


def decide_route(
    action: ActionView,
    policy: PolicyView | None,
    confidence: Decimal | None,
    risk_flags: Sequence[str],
    recipient: RecipientView,
) -> RouteDecision:
    if action.action_type in NEVER_AUTOMATIC or action.action_type in PERSON_ONLY:
        return _ask(RouteReason.NEVER_AUTOMATIC)
    if recipient.first_contact:
        return _ask(RouteReason.FIRST_CONTACT)
    if recipient.recipient_class in SENSITIVE_RECIPIENT_CLASSES:
        return _ask(RouteReason.SENSITIVE_RECIPIENT)
    if risk_flags:
        return _ask(RouteReason.RISK_FLAGS)
    if policy is None:
        return _ask(RouteReason.NO_POLICY)
    if (
        policy.automation != action.automation
        or policy.action_type != action.action_type
        or policy.recipient_class != recipient.recipient_class
    ):
        return _ask(RouteReason.POLICY_MISMATCH)
    if policy.level is AutonomyLevel.ALWAYS_ASK:
        return _ask(RouteReason.ALWAYS_ASK)
    # Here the level is above always_ask: `gate_allows` is False when the pair has no gate.
    if not gate_allows(action.action_type, recipient.recipient_class, policy.level):
        return _ask(RouteReason.NO_GATE)
    if untrusted_trigger(action.action_type, action.trigger_provenance):
        return _ask(RouteReason.UNTRUSTED_TRIGGER)
    if not automatic_content(action.content_provenance):
        return _ask(RouteReason.AI_FREE_TEXT)
    if not conditions_match(policy.conditions, action):
        return _ask(RouteReason.CONDITIONS_NOT_MET)
    threshold = policy.confidence_threshold
    if policy.level is AutonomyLevel.ASK_IF_UNSURE and threshold is None:
        threshold = DEFAULT_CONFIDENCE_THRESHOLD
    if threshold is not None and (confidence is None or confidence < threshold):
        return _ask(RouteReason.LOW_CONFIDENCE)
    return RouteDecision(ApprovalRoute.AUTO_WITH_UNDO, RouteReason.POLICY_ALLOWS)


def _as_str_set(value: object) -> set[str] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return {v.lower() for v in value}


def conditions_match(conditions: Mapping[str, object], action: ActionView) -> bool:
    """True only when every condition is understood and satisfied."""
    if set(conditions) - CONDITION_KEYS:
        return False
    if "channels" in conditions:
        channels = _as_str_set(conditions["channels"])
        if channels is None or action.channel is None or action.channel.lower() not in channels:
            return False
    if "party_ids" in conditions:
        parties = _as_str_set(conditions["party_ids"])
        if parties is None or action.party_id is None or str(action.party_id) not in parties:
            return False
    if "max_amount" in conditions or "currency" in conditions:
        return _amount_within(conditions, action)
    return True


def _amount_within(conditions: Mapping[str, object], action: ActionView) -> bool:
    raw_max, currency = conditions.get("max_amount"), conditions.get("currency")
    if not isinstance(raw_max, str) or not isinstance(currency, str):
        return False
    try:
        limit = Decimal(raw_max)
    except InvalidOperation:
        return False
    if not limit.is_finite():
        return False
    if action.money_amount is None:
        # No money involved: an amount cap is trivially satisfied.
        return action.money_currency is None
    return action.money_currency == currency.upper() and action.money_amount <= limit


def policy_violation(
    action_type: ActionType, recipient_class: RecipientClass, level: AutonomyLevel
) -> RouteReason | None:
    """Why a policy may not be stored at this level (None when it may)."""
    if level is AutonomyLevel.ALWAYS_ASK:
        return None
    if action_type in NEVER_AUTOMATIC or action_type in PERSON_ONLY:
        return RouteReason.NEVER_AUTOMATIC
    if recipient_class in SENSITIVE_RECIPIENT_CLASSES:
        return RouteReason.SENSITIVE_RECIPIENT
    return None


# ---------------------------------------------------------------- recipient classes

# Most sensitive first: a party with several roles gets the most cautious class.
_CLASS_BY_ROLE: tuple[tuple[RecipientClass, frozenset[PartyRole]], ...] = (
    (RecipientClass.BANK, frozenset({PartyRole.BANK})),
    (
        RecipientClass.CUSTOMER,
        frozenset({PartyRole.CUSTOMER, PartyRole.CONSIGNEE, PartyRole.NOTIFY_PARTY}),
    ),
    (RecipientClass.SUPPLIER, frozenset({PartyRole.SUPPLIER})),
    (
        RecipientClass.REGULAR_FORWARDER,
        frozenset(
            {
                PartyRole.FREIGHT_FORWARDER,
                PartyRole.CUSTOMS_BROKER,
                PartyRole.SHIPPING_LINE,
                PartyRole.TRUCKER,
            }
        ),
    ),
)


def classify_recipient(roles: Sequence[str]) -> RecipientClass:
    """Recipient class from a party's master-data roles (never from message text)."""
    valid = {r.value for r in PartyRole}
    known = {PartyRole(r) for r in roles if r in valid}
    for recipient_class, matching in _CLASS_BY_ROLE:
        if known & matching:
            return recipient_class
    return RecipientClass.OTHER


def effective_recipient_class(
    recipient_class: RecipientClass, first_contact: bool
) -> RecipientClass:
    return RecipientClass.NEW_RECIPIENT if first_contact else recipient_class


# ---------------------------------------------------------------- earned autonomy


@dataclass(frozen=True)
class EarnedStats:
    consecutive_approved_as_is: int = 0
    approved_as_is_total: int = 0
    edited_total: int = 0
    rejected_total: int = 0
    last_rejection_at: datetime | None = None
    last_decision_at: datetime | None = None

    @property
    def last_decision_was_rejection(self) -> bool:
        return (
            self.last_rejection_at is not None and self.last_rejection_at == self.last_decision_at
        )


def record_decision(stats: EarnedStats, kind: FeedbackKind, at: datetime) -> EarnedStats:
    """The stats after one human decision. Thumbs up/down don't count towards autonomy."""
    match kind:
        case FeedbackKind.APPROVE_AS_IS:
            return EarnedStats(
                consecutive_approved_as_is=stats.consecutive_approved_as_is + 1,
                approved_as_is_total=stats.approved_as_is_total + 1,
                edited_total=stats.edited_total,
                rejected_total=stats.rejected_total,
                last_rejection_at=stats.last_rejection_at,
                last_decision_at=at,
            )
        case FeedbackKind.EDIT:
            return EarnedStats(
                consecutive_approved_as_is=0,
                approved_as_is_total=stats.approved_as_is_total,
                edited_total=stats.edited_total + 1,
                rejected_total=stats.rejected_total,
                last_rejection_at=stats.last_rejection_at,
                last_decision_at=at,
            )
        case FeedbackKind.REJECT:
            return EarnedStats(
                consecutive_approved_as_is=0,
                approved_as_is_total=stats.approved_as_is_total,
                edited_total=stats.edited_total,
                rejected_total=stats.rejected_total + 1,
                last_rejection_at=at,
                last_decision_at=at,
            )
        case _:
            return stats


@dataclass(frozen=True)
class LevelSuggestion:
    direction: str  # "raise" | "lower"
    to_level: AutonomyLevel


def suggest_level(
    level: AutonomyLevel,
    stats: EarnedStats,
    action_type: ActionType,
    recipient_class: RecipientClass,
    *,
    raise_after: int = DEFAULT_RAISE_AFTER,
) -> LevelSuggestion | None:
    """A suggestion for a person to accept. Nothing here ever changes a level by itself."""
    index = LEVEL_LADDER.index(level)
    if stats.last_decision_was_rejection and index > 0:
        return LevelSuggestion("lower", LEVEL_LADDER[index - 1])
    if stats.consecutive_approved_as_is >= raise_after and index < len(LEVEL_LADDER) - 1:
        target = LEVEL_LADDER[index + 1]
        # The autonomy gate (ADR 0213) is checked when a person accepts the suggestion.
        if policy_violation(action_type, recipient_class, target) is None:
            return LevelSuggestion("raise", target)
    return None
