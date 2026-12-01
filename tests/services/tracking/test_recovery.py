"""ExceptionPlanner options: 2-3 per problem, with deterministic delay, cost and buyer impact."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.approval_constants import ActionType
from app.core.tracking_constants import (
    BuyerImpact,
    ExceptionKind,
    MessageRecipientRole,
    RecoveryOptionKey,
)
from app.services.tracking.recovery import (
    AlternativeQuote,
    ExceptionFacts,
    Money,
    buyer_impact,
    days_between,
    plan_options,
)

ETD = datetime(2031, 3, 10, tzinfo=UTC)
ETA = ETD + timedelta(days=21)
BOOKED = uuid.uuid4()
ALT = AlternativeQuote(
    quote_id=uuid.uuid4(),
    provider_party_id=uuid.uuid4(),
    provider_name="Synthetic Forwarding",
    landed=Money(Decimal("2450.00"), "USD"),
    transit_days=18,
    extra_cost=Money(Decimal("300.00"), "USD"),
)


def facts(kind: ExceptionKind, **kw: object) -> ExceptionFacts:
    base: dict[str, object] = {
        "kind": kind,
        "ref": "EXP-0001",
        "etd": ETD,
        "eta": ETA,
        "planned_etd": ETD,
        "planned_eta": ETA,
        "current_transit_days": 21,
        "booked_party_id": BOOKED,
        "booking_number": "SYNBK1",
    }
    base.update(kw)
    return ExceptionFacts(**base)  # type: ignore[arg-type]


def keys(options: list) -> list[RecoveryOptionKey]:  # type: ignore[type-arg]
    return [o.key for o in options]


def test_rolled_container_without_alternative_gives_two_options() -> None:
    options = plan_options(facts(ExceptionKind.ROLLED_CONTAINER))
    assert keys(options) == [RecoveryOptionKey.PRIORITY_LOADING, RecoveryOptionKey.NEXT_SAILING]
    priority, nxt = options
    assert (priority.delay_days, priority.cost_known, priority.buyer_impact) == (
        0,
        False,
        BuyerImpact.NONE,
    )
    # Default weekly service: a week later, buyer impact major.
    assert (nxt.delay_days, nxt.buyer_impact) == (7, BuyerImpact.MAJOR)
    assert nxt.new_eta == ETA + timedelta(days=7)
    assert [m.recipient for m in nxt.messages] == [
        MessageRecipientRole.BOOKED_CARRIER,
        MessageRecipientRole.CUSTOMER,
    ]
    assert nxt.messages[0].party_id == BOOKED
    assert nxt.messages[1].action_type is ActionType.SEND_BUYER_UPDATE


def test_next_sailing_uses_the_tracked_vessel_when_known() -> None:
    options = plan_options(
        facts(ExceptionKind.ROLLED_CONTAINER, next_sailing_etd=ETD + timedelta(days=3, hours=2))
    )
    nxt = options[1]
    assert nxt.delay_days == 4
    assert nxt.buyer_impact is BuyerImpact.MAJOR


def test_rolled_container_with_alternative_gives_three_options() -> None:
    options = plan_options(facts(ExceptionKind.ROLLED_CONTAINER, alternative=ALT))
    assert keys(options)[-1] is RecoveryOptionKey.REBOOK_OTHER_CARRIER
    rebook = options[-1]
    # A week to the next sailing, but 3 days faster in transit.
    assert rebook.delay_days == 4
    assert rebook.extra_cost == Money(Decimal("300.00"), "USD")
    assert rebook.quote_id == ALT.quote_id
    assert rebook.data["cost_basis"] == "difference"
    roles = [m.recipient for m in rebook.messages]
    assert roles == [
        MessageRecipientRole.QUOTE_PROVIDER,
        MessageRecipientRole.BOOKED_CARRIER,
        MessageRecipientRole.CUSTOMER,
    ]
    assert rebook.messages[0].party_id == ALT.provider_party_id


def test_rebook_without_a_current_quote_costs_the_full_landed_amount() -> None:
    alt = AlternativeQuote(
        quote_id=ALT.quote_id,
        provider_party_id=ALT.provider_party_id,
        provider_name="X",
        landed=Money(Decimal("2450.00"), "USD"),
    )
    rebook = plan_options(facts(ExceptionKind.ROLLED_CONTAINER, alternative=alt))[-1]
    assert rebook.extra_cost == Money(Decimal("2450.00"), "USD")
    assert rebook.data["cost_basis"] == "landed"
    assert rebook.delay_days == 7


def test_missed_cutoff_starts_with_late_acceptance() -> None:
    options = plan_options(facts(ExceptionKind.MISSED_CUTOFF, alternative=ALT))
    assert keys(options) == [
        RecoveryOptionKey.LATE_ACCEPTANCE,
        RecoveryOptionKey.NEXT_SAILING,
        RecoveryOptionKey.REBOOK_OTHER_CARRIER,
    ]
    assert options[0].follow_up_hours == (6,)


@pytest.mark.parametrize("kind", [ExceptionKind.ETA_SLIP, ExceptionKind.TRANSSHIPMENT_DELAY])
def test_delays_at_sea(kind: ExceptionKind) -> None:
    options = plan_options(facts(kind, eta=ETA + timedelta(days=2, hours=3)))
    assert keys(options) == [
        RecoveryOptionKey.INFORM_BUYER,
        RecoveryOptionKey.EXPEDITE_ON_ARRIVAL,
        RecoveryOptionKey.MONITOR,
    ]
    inform, expedite, monitor = options
    assert inform.delay_days == 3
    assert inform.buyer_impact is BuyerImpact.MINOR
    assert expedite.delay_days == 2
    assert monitor.messages == ()
    assert monitor.follow_up_hours == (48,)


@pytest.mark.parametrize("kind", list(ExceptionKind))
def test_every_kind_gives_two_or_three_options_with_a_task(kind: ExceptionKind) -> None:
    for alternative in (None, ALT):
        options = plan_options(facts(kind, alternative=alternative))
        assert 2 <= len(options) <= 3
        assert all(o.tasks for o in options)
        assert len({o.key for o in options}) == len(options)


@pytest.mark.parametrize(
    ("delay", "impact"),
    [
        (None, BuyerImpact.MINOR),
        (0, BuyerImpact.NONE),
        (3, BuyerImpact.MINOR),
        (4, BuyerImpact.MAJOR),
    ],
)
def test_buyer_impact(delay: int | None, impact: BuyerImpact) -> None:
    assert buyer_impact(delay) is impact


def test_days_between() -> None:
    assert days_between(None, ETD) is None
    assert days_between(ETD - timedelta(days=1), ETD) == 0
    assert days_between(ETD + timedelta(hours=1), ETD) == 1
