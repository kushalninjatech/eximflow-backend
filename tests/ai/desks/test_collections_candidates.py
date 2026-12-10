"""The collections desk's candidates (#82, ADR 0456): only the actions the automation may
propose, money from the record on every reminder and message, `tasks.add` for questions, the
complaint pause, and plans within the selector's limits for any snapshot (hypothesis)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.ai.desks.base import CaseRef
from app.ai.desks.candidates import (
    AskPerson,
    CandidateType,
    OpenItem,
    ProposeApproval,
    SubmitCommand,
    Wait,
    check_plan,
)
from app.ai.desks.collections.snapshot import (
    MAX_ADVANCES,
    MAX_ADVICES,
    MAX_COMPLAINTS,
    MAX_FX_RECEIPTS,
    MAX_INCENTIVES,
)
from app.core.approval_constants import (
    AUTOMATION_ACTIONS,
    NEVER_AUTOMATIC,
    ActionType,
    AutomationKey,
)
from app.core.constants import Channel
from app.core.desk_constants import MAX_CANDIDATES, MAX_ITEMS, DeskKey
from app.schemas.approval import ProposalCreate
from app.services.ai_gateway import RecordTaskArgs
from tests.ai.desks.test_collections_items import (
    BANK,
    BANK_CONTACT,
    BUYER,
    BUYER_CONTACT,
    CASES,
    CLAIM,
    DESK,
    INVOICE,
    NOW,
    PAYMENT,
    bank,
    buyer,
    in_pack,
    short_paid,
    snap,
)

ALLOWED = AUTOMATION_ACTIONS[AutomationKey.COLLECTIONS_DESK]
OFFERED = {ActionType.SEND_PAYMENT_REMINDER, ActionType.REQUEST_AMENDMENT, ActionType.SEND_MESSAGE}
MONEY_ACTIONS = {ActionType.MOVE_MONEY, ActionType.CHANGE_BANK_DETAILS}
COMPLAINT = {
    "complaint__count": 1,
    "complaint__0__id": CLAIM,
    "complaint__0__kind": "claim",
    "complaint__0__ref": "CLM-26-0007",
}


def plan(**facts: Any) -> list[CandidateType]:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    candidates = DESK.candidates(snapshot, items, now=NOW)
    check_plan(items, candidates)
    return candidates


def in_bounds(candidates: list[CandidateType], snapshot_outstanding: Decimal | None = None) -> None:
    for c in candidates:
        assert not isinstance(c, SubmitCommand)
        assert c.kind != "start_job"
        if isinstance(c, AskPerson):
            assert DESK.ask_command == "tasks.add"
            assert DESK.ask_command in DESK.commands
        if isinstance(c, ProposeApproval):
            p = c.proposal
            assert p.action_type not in MONEY_ACTIONS
            assert p.action_type in OFFERED
            assert p.action_type in ALLOWED
            assert p.action_type not in NEVER_AUTOMATIC
            # Money from the record on every reminder and message about an amount.
            assert p.money is not None
            assert isinstance(p.money.amount, Decimal)
            if p.action_type is ActionType.SEND_PAYMENT_REMINDER and snapshot_outstanding:
                assert p.money.amount == snapshot_outstanding
            assert p.recipient_party_id is not None
            assert p.recipient_contact_ids
            ProposalCreate.model_validate(
                {
                    **p.model_dump(exclude={"risk_flags", "recipient_contact_ids"}),
                    "recipient_contact_ids": list(p.recipient_contact_ids),
                    "automation": DESK.automation,
                    "desk_case_id": uuid.uuid4(),
                }
            )
        assert "agent" not in c.label.lower()


AMOUNTS = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("999999"), places=2)


@st.composite
def snapshots(draw: st.DrawFn) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    ccy = draw(st.sampled_from(["USD", "EUR", "JPY", "INR"]))
    total = draw(AMOUNTS)
    status = draw(st.sampled_from(["draft", "open", "partially_paid", "paid", "credited"]))
    left = draw(st.sampled_from([Decimal(0), total, total / 2, Decimal("45.00")]))
    facts.update(
        invoice__currency=ccy,
        invoice__status=status,
        invoice__total=total,
        invoice__outstanding=left,
        invoice__direction=draw(st.sampled_from(["export", "import"])),
        invoice__due_date=NOW.date() + timedelta(days=draw(st.integers(-200, 40))),
        invoice__ref=draw(st.none() | st.just("INV-26-0311")),
        receipt__count=draw(st.integers(0, 3)),
        receipt__received=total - left,
        receipt__cross_currency=draw(st.booleans()),
        charges__band=draw(st.sampled_from([Decimal(0), Decimal("100.00")])),
    )
    n = draw(st.integers(0, MAX_FX_RECEIPTS)) if facts["receipt__cross_currency"] else 0
    facts["receipt__fx__count"] = n
    for i in range(n):
        # Some converted receipts are also the buyer's unmatched payments (same id).
        facts[f"receipt__fx__{i}__id"] = str(uuid.UUID(int=100 + i))
        facts[f"receipt__fx__{i}__amount"] = draw(AMOUNTS)
        facts[f"receipt__fx__{i}__currency"] = "USD"
        facts[f"receipt__fx__{i}__value_date"] = date(2026, 12, 1)
    n = draw(st.integers(0, MAX_ADVICES))
    facts["advice__count"] = n
    for i in range(n):
        facts[f"advice__{i}__id"] = str(uuid.UUID(int=100 + i))
        facts[f"advice__{i}__amount"] = draw(AMOUNTS)
        facts[f"advice__{i}__currency"] = draw(st.sampled_from(["USD", "EUR"]))
        facts[f"advice__{i}__value_date"] = date(2026, 12, 1)
    n = draw(st.integers(0, MAX_ADVANCES))
    facts["advance__count"] = n
    for i in range(n):
        facts[f"advance__{i}__id"] = str(uuid.UUID(int=200 + i))
        facts[f"advance__{i}__amount"] = draw(AMOUNTS)
        facts[f"advance__{i}__currency"] = "USD"
    if draw(st.booleans()):
        facts.update(in_pack())
        facts["realisation__deadline"] = draw(st.none() | st.just(date(2027, 1, 5)))
        facts["realisation__realised"] = draw(st.booleans())
    n = draw(st.integers(0, MAX_INCENTIVES))
    facts["incentive__count"] = n
    for i in range(n):
        facts[f"incentive__{i}__id"] = str(uuid.UUID(int=300 + i))
        facts[f"incentive__{i}__programme"] = "RODTEP"
        facts[f"incentive__{i}__blockers"] = ["declaration_missing"]
        facts[f"incentive__{i}__deadline"] = draw(st.none() | st.just(date(2027, 3, 31)))
    if draw(st.booleans()):
        facts.update(
            lc__present=True,
            lc__submission=str(uuid.UUID(int=400)),
            lc__ref=draw(st.none() | st.just("BS-26-0042")),
            lc__maturity=NOW.date() + timedelta(days=draw(st.integers(-10, 30))),
            lc__amount=draw(st.none() | AMOUNTS),
            lc__currency="USD",
        )
    n = draw(st.integers(0, MAX_COMPLAINTS))
    facts["complaint__count"] = n
    for i in range(n):
        facts[f"complaint__{i}__id"] = str(uuid.UUID(int=500 + i))
        facts[f"complaint__{i}__kind"] = draw(st.sampled_from(["claim", "case"]))
        facts[f"complaint__{i}__ref"] = draw(st.none() | st.just(f"CLM-{i}"))
    if draw(st.booleans()):
        facts.update(buyer())
        facts["party__buyer__channel"] = draw(st.sampled_from(["email", "whatsapp"]))
    if draw(st.booleans()):
        facts.update(bank())
    return facts


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(snapshots())
def test_ac2_never_money_actions(facts: dict[str, Any]) -> None:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    candidates = DESK.candidates(snapshot, items, now=NOW)
    check_plan(items, candidates)
    assert len(items) <= MAX_ITEMS
    assert len(candidates) <= MAX_CANDIDATES
    assert {c.item_key for c in candidates} <= {i.key for i in items}
    outstanding = facts["invoice__outstanding"]
    in_bounds(candidates, outstanding if outstanding > 0 else None)
    # Stable ids: the same snapshot builds the same candidates.
    again = DESK.candidates(snapshot, DESK.open_items(snapshot, now=NOW), now=NOW)
    assert [c.id for c in again] == [c.id for c in candidates]


def test_ac2_desk_contract() -> None:
    assert DESK.key is DeskKey.COLLECTIONS
    assert DESK.commands == frozenset({"tasks.add"})
    assert DESK.jobs == frozenset()
    assert DESK.ask_command == "tasks.add"
    assert DESK.selector_task == "desk_plan_collections"
    assert DESK.subject_type.value == "invoice"
    assert DESK.opens_on == frozenset({"invoice.finalized", "invoice.issued"})
    assert "desk.handoff" not in DESK.opens_on | DESK.wakes_on
    assert not MONEY_ACTIONS & ALLOWED


def test_overdue_reminder_goes_to_the_buyer_with_the_records_amount() -> None:
    [c] = plan(**CASES["invoice_overdue"][0], **buyer())
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.SEND_PAYMENT_REMINDER
    assert (p.channel, p.recipient_party_id) == (Channel.EMAIL, uuid.UUID(BUYER))
    assert p.recipient_contact_ids == (uuid.UUID(BUYER_CONTACT),)
    assert p.money is not None
    assert (p.money.amount, p.money.currency) == (Decimal("18400.0000"), "USD")
    assert (p.subject_type, p.subject_id) == ("invoice", INVOICE)
    assert "USD 18,400.00" in str(p.payload["body"])
    assert "39 days overdue" in str(p.payload["body"])
    # A later bucket is another rung of the ladder: another template and another id.
    [later] = plan(
        **{**CASES["invoice_overdue"][0], "invoice__due_date": date(2026, 9, 1)}, **buyer()
    )
    assert isinstance(later, ProposeApproval)
    assert later.id != c.id
    assert later.proposal.payload["subject"] != p.payload["subject"]
    in_bounds([c, later])


def test_no_contact_means_a_task() -> None:
    [c] = plan(**CASES["invoice_overdue"][0])
    assert isinstance(c, AskPerson)
    assert "Chase" in c.title


def test_ac4_complaint_pauses_ladder() -> None:
    for code in ("invoice_due_soon", "invoice_overdue"):
        facts = {**CASES[code][0], **buyer()}
        paused = plan(**facts, **COMPLAINT)
        assert not any(
            isinstance(c, ProposeApproval)
            and c.proposal.action_type is ActionType.SEND_PAYMENT_REMINDER
            for c in paused
        )
        assert all(isinstance(c, Wait) for c in paused)
        assert {c.reason for c in paused if isinstance(c, Wait)} == {"complaint_open"}
        # The complaint closes: the ladder resumes with the reminder.
        [resumed] = plan(**facts)
        assert isinstance(resumed, ProposeApproval)
        assert resumed.proposal.action_type is ActionType.SEND_PAYMENT_REMINDER


def test_short_payment_offers_a_task_and_a_message_to_the_buyer() -> None:
    ask, message = plan(**short_paid(), **buyer())
    assert isinstance(ask, AskPerson)
    assert ask.label == "Book 45.00 USD as bank charges or ask the buyer"
    assert ask.due_at is not None
    assert isinstance(message, ProposeApproval)
    p = message.proposal
    assert p.action_type is ActionType.SEND_MESSAGE
    assert p.recipient_party_id == uuid.UUID(BUYER)
    assert p.money is not None
    assert (p.money.amount, p.money.currency) == (Decimal("45.0000"), "USD")
    assert "USD 18,355.00" in str(p.payload["body"])
    in_bounds([ask, message])
    # Without a contact only the task.
    [only] = plan(**short_paid())
    assert isinstance(only, AskPerson)


def test_lc_maturity_waits_then_asks_the_bank() -> None:
    facts = {**CASES["lc_maturity"][0], **bank()}
    [waiting] = plan(**facts)
    assert isinstance(waiting, Wait)
    assert waiting.until is not None
    matured = {**facts, "lc__maturity": date(2026, 12, 1)}
    [message] = plan(**matured)
    assert isinstance(message, ProposeApproval)
    assert message.proposal.action_type is ActionType.SEND_MESSAGE
    assert message.proposal.recipient_party_id == uuid.UUID(BANK)
    assert message.proposal.recipient_contact_ids == (uuid.UUID(BANK_CONTACT),)
    [ask] = plan(**{**matured, "party__bank__contact": None})
    assert isinstance(ask, AskPerson)


def test_questions_are_tasks_on_the_invoice() -> None:
    for code in ("payment_advice_unmatched", "advance_unapplied", "incentive_blocker"):
        [c] = plan(**CASES[code][0])
        assert isinstance(c, AskPerson), code
    [c] = plan(**{**CASES["proceeds_deadline"][0], **in_pack()})
    assert isinstance(c, AskPerson)
    case = CaseRef(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        desk=DeskKey.COLLECTIONS,
        subject_type="invoice",
        subject_id=INVOICE,
    )
    args = DESK.ask_args(case, c)
    parsed = RecordTaskArgs.model_validate(args)
    assert (parsed.subject_type, parsed.subject_id) == ("invoice", INVOICE)
    assert parsed.task.title == c.title
    assert parsed.task.due_at == c.due_at
    assert parsed.task.assignee_type == "human"


def test_reminder_id_is_stable_within_a_rung() -> None:
    """The body shows today's days late and balance, but the id (the runtime's dedupe key) is
    the item's rung, the action and the recipient: one approval per rung, not one per turn."""
    due = date(2026, 11, 30)
    facts = {**buyer(), "invoice__due_date": due}
    ids = []
    for days, left in ((1, "18400.0000"), (2, "18400.0000"), (8, "9200.0000")):
        now = datetime.combine(due + timedelta(days=days), time(9), UTC)
        snapshot = snap(**facts, invoice__outstanding=Decimal(left))
        items = DESK.open_items(snapshot, now=now)
        [c] = DESK.candidates(snapshot, items, now=now)
        assert isinstance(c, ProposeApproval)
        assert c.item_key == "invoice_overdue:1_30"
        assert f"{days} days past due" in str(c.proposal.payload["body"])
        ids.append(c.id)
    assert len(set(ids)) == 1
    # Day 31 is the next rung: a new reminder.
    now = datetime.combine(due + timedelta(days=31), time(9), UTC)
    snapshot = snap(**facts)
    [nxt] = DESK.candidates(snapshot, DESK.open_items(snapshot, now=now), now=now)
    assert nxt.item_key == "invoice_overdue:31_60"
    assert nxt.id not in ids


def test_converted_receipt_is_an_unmatched_payment_not_a_reminder() -> None:
    """A USD receipt converted onto a EUR invoice leaves 40.00: a person checks the match."""
    facts = {
        **buyer(),
        **short_paid(),
        "invoice__currency": "EUR",
        "invoice__due_date": date(2026, 11, 1),
        "invoice__outstanding": Decimal("40.0000"),
        "receipt__cross_currency": True,
        "receipt__fx__count": 1,
        "receipt__fx__0__id": PAYMENT,
        "receipt__fx__0__amount": Decimal("19900.0000"),
        "receipt__fx__0__currency": "USD",
        "receipt__fx__0__value_date": date(2026, 12, 8),
    }
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    assert [i.key for i in items] == [f"payment_advice_unmatched:{PAYMENT}"]
    assert "USD 19,900.00" in items[0].title
    [c] = DESK.candidates(snapshot, items, now=NOW)
    assert isinstance(c, AskPerson)
    assert "USD 19,900.00" in c.title
    # The same payment also unmatched in part (listed as an advice): one item, not two.
    both = {
        **facts,
        "advice__count": 1,
        "advice__0__id": PAYMENT,
        "advice__0__amount": Decimal("100.0000"),
        "advice__0__currency": "USD",
        "advice__0__value_date": date(2026, 12, 8),
    }
    assert [i.key for i in plan_items(both)] == [f"payment_advice_unmatched:{PAYMENT}"]


def test_deadlines_are_midnight_in_the_workspace_zone() -> None:
    nz = snap(invoice__due_date=date(2026, 12, 14), tenant__timezone="Pacific/Auckland")
    [item] = DESK.open_items(nz, now=NOW)
    # Midnight 14 Dec in Auckland (NZDT, UTC+13) is 11:00 UTC on 13 Dec.
    assert item.deadline == datetime(2026, 12, 13, 11, 0, tzinfo=UTC)


def plan_items(facts: dict[str, Any]) -> list[OpenItem]:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    check_plan(items, DESK.candidates(snapshot, items, now=NOW))
    return items
