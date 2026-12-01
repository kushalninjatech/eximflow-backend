"""ExceptionPlanner options: when the plan breaks, 2-3 recovery options with their consequences.
Pure and deterministic (BUILD_PROMPT §8.12, ADR 0057).

Each option says what it costs (extra money, `None` when nobody can know yet), how many days it
adds, what that means for the buyer, and which messages, tasks and follow-up timers it needs. The
wording of the messages is written separately (a model with only these facts, or templates); a
person picks the option.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from app.core.approval_constants import ActionType
from app.core.tracking_constants import (
    BuyerImpact,
    ExceptionKind,
    MessageRecipientRole,
    RecoveryOptionKey,
)

# A typical weekly liner service: the next sailing is a week later unless tracking says otherwise.
DEFAULT_SERVICE_FREQUENCY = timedelta(days=7)
MAJOR_DELAY_DAYS = 3
MONITOR_HOURS = 48


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class AlternativeQuote:
    quote_id: uuid.UUID
    provider_party_id: uuid.UUID
    provider_name: str
    landed: Money
    transit_days: int | None = None
    # Landed cost minus the current booking's quote, when both are in one currency.
    extra_cost: Money | None = None


@dataclass(frozen=True)
class ExceptionFacts:
    kind: ExceptionKind
    ref: str
    etd: datetime | None = None
    eta: datetime | None = None
    # What the plan was before it broke.
    planned_etd: datetime | None = None
    planned_eta: datetime | None = None
    # The carrier's next sailing for the cargo (from tracking), when known.
    next_sailing_etd: datetime | None = None
    current_transit_days: int | None = None
    booked_party_id: uuid.UUID | None = None
    booking_number: str | None = None
    alternative: AlternativeQuote | None = None


@dataclass(frozen=True)
class MessagePlan:
    recipient: MessageRecipientRole
    action_type: ActionType
    # Which template / wording slot to use.
    topic: str
    party_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TaskPlan:
    topic: str
    due_in_hours: int


@dataclass(frozen=True)
class RecoveryOption:
    key: RecoveryOptionKey
    delay_days: int | None
    extra_cost: Money | None
    cost_known: bool
    buyer_impact: BuyerImpact
    new_eta: datetime | None
    messages: tuple[MessagePlan, ...] = ()
    tasks: tuple[TaskPlan, ...] = ()
    follow_up_hours: tuple[int, ...] = ()
    quote_id: uuid.UUID | None = None
    data: dict[str, str] = field(default_factory=dict)


def days_between(later: datetime | None, earlier: datetime | None) -> int | None:
    if later is None or earlier is None:
        return None
    return max(0, math.ceil((later - earlier).total_seconds() / 86400))


def buyer_impact(delay_days: int | None) -> BuyerImpact:
    if delay_days is None:
        return BuyerImpact.MINOR
    if delay_days == 0:
        return BuyerImpact.NONE
    return BuyerImpact.MINOR if delay_days <= MAJOR_DELAY_DAYS else BuyerImpact.MAJOR


def _shift(at: datetime | None, days: int | None) -> datetime | None:
    return at + timedelta(days=days) if at is not None and days is not None else None


def _buyer() -> MessagePlan:
    return MessagePlan(MessageRecipientRole.CUSTOMER, ActionType.SEND_BUYER_UPDATE, "buyer")


def _carrier(topic: str, party: uuid.UUID | None) -> MessagePlan:
    return MessagePlan(MessageRecipientRole.BOOKED_CARRIER, ActionType.SEND_MESSAGE, topic, party)


def _option(
    key: RecoveryOptionKey,
    facts: ExceptionFacts,
    delay: int | None,
    *,
    cost: Money | None,
    cost_known: bool,
    messages: tuple[MessagePlan, ...],
    follow_up: tuple[int, ...] = (),
    quote_id: uuid.UUID | None = None,
    data: dict[str, str] | None = None,
) -> RecoveryOption:
    base_eta = facts.planned_eta or facts.eta
    return RecoveryOption(
        key=key,
        delay_days=delay,
        extra_cost=cost,
        cost_known=cost_known,
        buyer_impact=buyer_impact(delay),
        new_eta=_shift(base_eta, delay),
        messages=messages,
        tasks=(TaskPlan(key.value, 24),),
        follow_up_hours=follow_up,
        quote_id=quote_id,
        data=data or {},
    )


def _next_sailing_delay(facts: ExceptionFacts) -> int:
    known = days_between(facts.next_sailing_etd, facts.planned_etd or facts.etd)
    return known if known is not None else DEFAULT_SERVICE_FREQUENCY.days


def _rebook(facts: ExceptionFacts) -> RecoveryOption | None:
    alt = facts.alternative
    if alt is None:
        return None
    # A new booking needs about a week to get on a sailing; then compare the transit times.
    delay = DEFAULT_SERVICE_FREQUENCY.days
    if alt.transit_days is not None and facts.current_transit_days is not None:
        delay = max(0, delay + alt.transit_days - facts.current_transit_days)
    return _option(
        RecoveryOptionKey.REBOOK_OTHER_CARRIER,
        facts,
        delay,
        cost=alt.extra_cost or alt.landed,
        cost_known=True,
        messages=(
            MessagePlan(
                MessageRecipientRole.QUOTE_PROVIDER,
                ActionType.SEND_MESSAGE,
                "rebook_other_carrier_provider",
                alt.provider_party_id,
            ),
            _carrier("rebook_other_carrier_carrier", facts.booked_party_id),
            _buyer(),
        ),
        follow_up=(24,),
        quote_id=alt.quote_id,
        data={
            "provider": alt.provider_name,
            "amount": f"{alt.landed.amount} {alt.landed.currency}",
            "cost_basis": "difference" if alt.extra_cost is not None else "landed",
        },
    )


def plan_options(facts: ExceptionFacts) -> list[RecoveryOption]:
    """2-3 options, most conservative (least delay, then known cost) first."""
    options: list[RecoveryOption] = []
    booked = facts.booked_party_id
    if facts.kind in (ExceptionKind.ROLLED_CONTAINER, ExceptionKind.MISSED_CUTOFF):
        if facts.kind is ExceptionKind.MISSED_CUTOFF:
            options.append(
                _option(
                    RecoveryOptionKey.LATE_ACCEPTANCE,
                    facts,
                    0,
                    cost=None,
                    cost_known=False,
                    messages=(_carrier("late_acceptance_carrier", booked),),
                    follow_up=(6,),
                )
            )
        else:
            options.append(
                _option(
                    RecoveryOptionKey.PRIORITY_LOADING,
                    facts,
                    0,
                    cost=None,
                    cost_known=False,
                    messages=(_carrier("priority_loading_carrier", booked),),
                    follow_up=(24,),
                )
            )
        options.append(
            _option(
                RecoveryOptionKey.NEXT_SAILING,
                facts,
                _next_sailing_delay(facts),
                cost=None,
                cost_known=True,
                messages=(_carrier("next_sailing_carrier", booked), _buyer()),
                follow_up=(24,),
            )
        )
        rebook = _rebook(facts)
        if rebook is not None:
            options.append(rebook)
    elif facts.kind in (ExceptionKind.TRANSSHIPMENT_DELAY, ExceptionKind.ETA_SLIP):
        slip = days_between(facts.eta, facts.planned_eta)
        options.append(
            _option(
                RecoveryOptionKey.INFORM_BUYER,
                facts,
                slip,
                cost=None,
                cost_known=True,
                messages=(_buyer(),),
            )
        )
        options.append(
            _option(
                RecoveryOptionKey.EXPEDITE_ON_ARRIVAL,
                facts,
                max(0, (slip or 0) - 1),
                cost=None,
                cost_known=False,
                messages=(_carrier("expedite_on_arrival_carrier", booked), _buyer()),
                follow_up=(48,),
            )
        )
        options.append(
            _option(
                RecoveryOptionKey.MONITOR,
                facts,
                slip,
                cost=None,
                cost_known=True,
                messages=(),
                follow_up=(MONITOR_HOURS,),
                data={"hours": str(MONITOR_HOURS)},
            )
        )
    else:  # pragma: no cover - every kind is handled above
        raise ValueError(f"no recovery options for {facts.kind}")
    return options[:3]
