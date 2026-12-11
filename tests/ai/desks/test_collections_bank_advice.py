"""#883 bank advice chase (ADR 0456 "Bank advice chase (#883)"), pure: the
`bank_advice_missing` item over hand-built snapshots (wait, rounds, the pack rule, a closed
invoice) and its candidates (a message to the bank party through Approvals, a new proposal per
round, a task for a person without a bank contact)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.ai.desks.candidates import AskPerson, CandidateType, OpenItem, ProposeApproval, check_plan
from app.ai.desks.collections.items import PRIORITY
from app.core.approval_constants import ActionType
from app.core.bank_advice_constants import BANK_ADVICE_FOLLOW_UP_DAYS, BANK_ADVICE_WAIT_DAYS
from app.core.constants import Channel
from app.core.copy.collections_desk import DESK_COLLECTIONS
from app.packs.registry import get_pack
from tests.ai.desks.test_collections_items import DESK, NOW, snap

PAYMENT = "01900000-0000-7000-8000-0000000008a1"
OTHER = "01900000-0000-7000-8000-0000000008a2"
AD_BANK = "01900000-0000-7000-8000-0000000008b1"
AD_CONTACT = "01900000-0000-7000-8000-0000000008c1"
TODAY = NOW.date()
DOCUMENT = "Inward remittance message (IRM)"


def advice(
    days_ago: int, *, payment: str = PAYMENT, n: int = 0, rule: bool = True
) -> dict[str, Any]:
    """A payment of USD 12,000.00 realised `days_ago` days ago, no remittance mapped."""
    return {
        "invoice__status": "paid",
        "invoice__outstanding": Decimal(0),
        "realisation__rule": True,
        "realisation__realised": False,
        "bank_advice__rule": rule,
        "bank_advice__document": DOCUMENT,
        "bank_advice__count": n + 1,
        f"bank_advice__{n}__payment_id": payment,
        f"bank_advice__{n}__realised_on": TODAY - timedelta(days=days_ago),
        f"bank_advice__{n}__amount": Decimal("12000.0000"),
        f"bank_advice__{n}__currency": "USD",
        f"bank_advice__{n}__account": "HDFC EEFC USD",
    }


def ad_bank(n: int = 0) -> dict[str, Any]:
    return {
        f"party__ad_bank_{n}__id": AD_BANK,
        f"party__ad_bank_{n}__name": "Synthetic Bank, Fort branch",
        f"party__ad_bank_{n}__contact": AD_CONTACT,
        f"party__ad_bank_{n}__channel": "email",
    }


def chase_items(**facts: Any) -> list[OpenItem]:
    return [
        i
        for i in DESK.open_items(snap(**facts), now=NOW)
        if i.key.startswith("bank_advice_missing")
    ]


def chase_candidates(**facts: Any) -> list[CandidateType]:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    candidates = DESK.candidates(snapshot, items, now=NOW)
    check_plan(items, candidates)
    return [c for c in candidates if c.item_key.startswith("bank_advice_missing")]


def midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def test_waits_seven_days() -> None:
    assert BANK_ADVICE_WAIT_DAYS == 7
    assert chase_items(**advice(6)) == []
    [item] = chase_items(**advice(7))
    assert item.key == f"bank_advice_missing:{PAYMENT}:0"
    assert item.waiting_on == "bank"
    assert item.priority == PRIORITY["bank_advice_missing"] == 58
    realised = TODAY - timedelta(days=7)
    assert item.deadline == midnight(realised + timedelta(days=14))
    assert item.title == (
        f"{DOCUMENT} not received yet for USD 12,000.00 paid on {realised.isoformat()} "
        "against INV-26-0311"
    )
    assert "bank_advice.0.payment_id" in item.facts


def test_rounds_every_seven_days() -> None:
    assert BANK_ADVICE_FOLLOW_UP_DAYS == 7
    [item] = chase_items(**advice(13))
    assert item.key.endswith(":0")
    [item] = chase_items(**advice(15))
    assert item.key == f"bank_advice_missing:{PAYMENT}:1"
    realised = TODAY - timedelta(days=15)
    assert item.deadline == midnight(realised + timedelta(days=21))
    [item] = chase_items(**advice(28))
    assert item.key.endswith(":3")
    # Two payments into two accounts: two items.
    two = {**advice(8), **advice(16, payment=OTHER, n=1)}
    assert sorted(i.key for i in chase_items(**two)) == sorted(
        [f"bank_advice_missing:{PAYMENT}:0", f"bank_advice_missing:{OTHER}:1"]
    )


def test_no_item_without_the_rule() -> None:
    # A pack without a remittance scheme: the snapshot says the rule does not apply.
    assert chase_items(**advice(20, rule=False)) == []
    # The rule itself: IN has a remittance scheme and a staged export realisation.
    pack = get_pack("IN")
    assert pack.remittance is not None
    assert pack.remittance.name == DOCUMENT


def test_no_item_on_closed_invoice() -> None:
    assert chase_items(**{**advice(20), "invoice__status": "cancelled"}) == []
    assert chase_items(**{**advice(20), "invoice__status": "credited"}) == []


def test_proposes_message_to_the_bank() -> None:
    [c] = chase_candidates(**advice(8), **ad_bank())
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.SEND_MESSAGE
    assert p.recipient_party_id == uuid.UUID(AD_BANK)
    assert p.recipient_contact_ids == (uuid.UUID(AD_CONTACT),)
    assert p.channel is Channel.EMAIL
    assert p.money is not None
    assert p.money.amount == Decimal("12000.0000")
    assert p.money.currency == "USD"
    realised = (TODAY - timedelta(days=8)).isoformat()
    assert p.payload["subject"] == f"{DOCUMENT} for USD 12,000.00 received on {realised}"
    body = str(p.payload["body"])
    assert body.startswith("Dear Synthetic Bank, Fort branch,")
    assert "HDFC EEFC USD" in body
    assert "INV-26-0311" in body
    assert DOCUMENT in body
    assert "reminder" not in body
    assert c.priority == 25
    assert "agent" not in (c.label + body + p.summary).lower()


def test_follow_up_round_is_a_new_proposal() -> None:
    [first] = chase_candidates(**advice(8), **ad_bank())
    [same] = chase_candidates(**advice(12), **ad_bank())
    [second] = chase_candidates(**advice(15), **ad_bank())
    assert isinstance(first, ProposeApproval)
    assert isinstance(same, ProposeApproval)
    assert isinstance(second, ProposeApproval)
    # Same round, same proposal (the runtime dedupes); the next round is a new one.
    assert first.id == same.id
    assert second.id != first.id
    assert "reminder" in str(second.proposal.payload["body"])
    assert DESK_COLLECTIONS["bank_advice_body_follow_up"] != DESK_COLLECTIONS["bank_advice_body"]


def test_without_contact_asks_a_person() -> None:
    realised = (TODAY - timedelta(days=8)).isoformat()
    expected = (
        f"Ask your bank for the {DOCUMENT} for USD 12,000.00 received on {realised} into "
        "HDFC EEFC USD (invoice INV-26-0311)"
    )
    # No bank party on the account.
    [c] = chase_candidates(**advice(8))
    assert isinstance(c, AskPerson)
    assert c.title == expected
    assert DESK.ask_command == "tasks.add"
    # A bank party without a contact.
    no_contact = {**ad_bank(), "party__ad_bank_0__contact": None}
    [c] = chase_candidates(**advice(8), **no_contact)
    assert isinstance(c, AskPerson)
    assert c.title == expected


def test_unknown_payment_asks_a_person() -> None:
    """An item whose payment is not in the snapshot never messages another payment's bank."""
    snapshot = snap(**advice(8), **ad_bank())
    [item] = [
        i for i in DESK.open_items(snapshot, now=NOW) if i.key.startswith("bank_advice_missing")
    ]
    stray = item.model_copy(update={"key": f"bank_advice_missing:{OTHER}:0"})
    [c] = DESK.candidates(snapshot, [stray], now=NOW)
    assert isinstance(c, AskPerson)
    assert c.title == stray.title
