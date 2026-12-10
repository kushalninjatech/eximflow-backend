"""The sales desk's candidates (#83, ADR 0456 "Sales desk (#83)"): only the allowed actions,
money from the quotation record, follow-ups that wait, and a quotation that no autonomy policy
can send on its own."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.ai.desks.candidates import (
    AskPerson,
    CandidateType,
    ProposeApproval,
    Wait,
    check_plan,
)
from app.ai.desks.sales.candidates import ACTIONS
from app.ai.desks.snapshot import Snapshot
from app.core.approval_constants import (
    AUTOMATION_ACTIONS,
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.order_constants import RequirementField
from app.core.provenance import ContentProvenance
from tests.ai.desks.test_sales_items import (
    CONTACT,
    DESK,
    DOCUMENT,
    NOW,
    QUOTATION,
    order,
    quotation,
    sent,
    snap,
)


def plan(snapshot: Snapshot, now: datetime = NOW) -> list[CandidateType]:
    items = DESK.open_items(snapshot, now=now)
    out = DESK.candidates(snapshot, items, now=now)
    check_plan(items, out)
    return out


def by_item(cands: list[CandidateType]) -> dict[str, list[CandidateType]]:
    out: dict[str, list[CandidateType]] = {}
    for c in cands:
        out.setdefault(c.item_key, []).append(c)
    return out


def test_desk_contract() -> None:
    assert DESK.commands == frozenset({"tasks.add"})
    assert DESK.ask_command == "tasks.add"
    assert DESK.jobs == frozenset()
    assert AUTOMATION_ACTIONS[AutomationKey.SALES_DESK] == ACTIONS


def test_clarifying_question_lists_the_missing_fields() -> None:
    [c] = by_item(plan(snap(analysis__done=True, analysis__gaps=["quantity", "packing"])))[
        "rfq_gaps"
    ]
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.SEND_MESSAGE
    assert p.subject_type == "requirement"
    assert [str(x) for x in p.recipient_contact_ids] == [CONTACT]
    body = str(p.payload["body"])
    assert "- the quantity, with its unit" in body
    assert "- the packing you prefer" in body
    assert p.money is None
    # Read from an outside enquiry: the runtime flags it untrusted, so a person approves.
    assert c.trigger_provenance.value == "ai_untrusted_input"


def test_clarifying_question_already_proposed_waits() -> None:
    [c] = by_item(
        plan(snap(analysis__done=True, analysis__gaps=["quantity"], clarify__pending=True))
    )["rfq_gaps"]
    assert isinstance(c, Wait)
    assert c.reason == "already_requested"


def test_no_contact_asks_a_person() -> None:
    [c] = by_item(
        plan(snap(analysis__done=True, analysis__gaps=["quantity"], party__buyer__contact=None))
    )["rfq_gaps"]
    assert isinstance(c, AskPerson)


def test_follow_up_waits_then_proposes_a_reminder() -> None:
    snapshot = snap(**sent(q0__valid_until=date(2026, 12, 31)))
    [early] = plan(snapshot)
    assert isinstance(early, Wait)
    assert early.until == datetime(2026, 12, 28, tzinfo=UTC)
    late = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
    [due] = plan(snapshot, now=late)
    assert isinstance(due, ProposeApproval)
    assert due.proposal.action_type is ActionType.SEND_REMINDER
    assert due.proposal.subject_type == "quotation"
    assert "31 Dec 2026" in str(due.proposal.payload["body"])


def test_clarifying_reminder_after_three_days() -> None:
    facts: dict[str, Any] = {
        "analysis__done": True,
        "analysis__gaps": ["quantity"],
        "clarify__sent_at": NOW - timedelta(days=4),
    }
    [c] = by_item(plan(snap(**facts)))["clarifying_question_unanswered"]
    assert isinstance(c, ProposeApproval)
    assert c.proposal.action_type is ActionType.SEND_REMINDER


def test_send_document_carries_the_quotation_and_its_total() -> None:
    [c] = plan(snap(**quotation()))
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.SEND_DOCUMENT
    assert (p.subject_type, str(p.subject_id)) == ("quotation", QUOTATION)
    assert p.payload["attachments"] == [DOCUMENT]
    assert p.money is not None
    assert (p.money.amount, p.money.currency) == (Decimal("19200.0000"), "EUR")


def test_send_without_a_document_asks_a_person() -> None:
    [c] = plan(snap(**quotation(q0__document=None)))
    assert isinstance(c, AskPerson)


def test_drafting_is_always_a_person() -> None:
    [c] = plan(snap(analysis__done=True, req__owner="01900000-0000-7000-8000-0000000000aa"))
    assert isinstance(c, AskPerson)
    assert str(c.assignee_user_id) == "01900000-0000-7000-8000-0000000000aa"
    assert c.due_at is not None


def test_po_differences_ask_and_amendment_request() -> None:
    cands = plan(snap(**order(po__diffs=["total", "line_unit"], po__rejected=["total"])))
    kinds = sorted(type(c).__name__ for c in cands)
    assert kinds == ["AskPerson", "ProposeApproval"]
    [msg] = [c for c in cands if isinstance(c, ProposeApproval)]
    assert msg.proposal.action_type is ActionType.SEND_MESSAGE
    assert "- the total" in str(msg.proposal.payload["body"])
    assert "unit of measure" not in str(msg.proposal.payload["body"])


def test_ids_are_stable_across_turns() -> None:
    a = [c.id for c in plan(snap(**quotation()))]
    b = [c.id for c in plan(snap(**quotation()))]
    assert a == b


# ------------------------------------------------------------------ hypothesis over snapshots

STATUSES = ["new", "analysing", "quoted", "won", "lost", "cancelled"]
Q_STATUSES = ["draft", "sent", "accepted"]


@st.composite
def snapshots(draw: st.DrawFn) -> Snapshot:
    facts: dict[str, Any] = {
        "req__status": draw(st.sampled_from(STATUSES)),
        "req__lines": draw(st.integers(0, 3)),
        "analysis__done": draw(st.booleans()),
        "analysis__gaps": draw(
            st.lists(st.sampled_from([f.value for f in RequirementField]), unique=True)
        ),
        "clarify__pending": draw(st.booleans()),
        "clarify__replied": draw(st.booleans()),
        "clarify__sent_at": draw(st.none() | st.just(NOW - timedelta(days=4))),
        "workspace__time_zone": draw(
            st.sampled_from(["UTC", "Europe/Berlin", "Asia/Kolkata", "America/New_York"])
        ),
    }
    if draw(st.booleans()):
        facts["party__buyer__contact"] = None
    n = draw(st.integers(0, 3))
    facts["q__live"] = facts["q__count"] = n
    for i in range(n):
        total = draw(
            st.none()
            | st.decimals(
                min_value=Decimal("0.0001"),
                max_value=Decimal("99999999"),
                places=4,
                allow_nan=False,
                allow_infinity=False,
            )
        )
        facts.update(
            {
                f"q__{i}__id": f"01900000-0000-7000-8000-0000000001{i:02d}",
                f"q__{i}__ref": f"QT-26-{100 + i}",
                f"q__{i}__revision": draw(st.integers(1, 3)),
                f"q__{i}__status": draw(st.sampled_from(Q_STATUSES)),
                f"q__{i}__lines": draw(st.integers(0, 2)),
                f"q__{i}__priced": draw(st.booleans()),
                f"q__{i}__valid_until": draw(
                    st.none() | st.dates(date(2026, 12, 1), date(2027, 2, 1))
                ),
                f"q__{i}__total": total,
                f"q__{i}__currency": draw(st.sampled_from(["EUR", "USD", "JPY"])),
                f"q__{i}__margin_blocked": draw(st.booleans()),
                f"q__{i}__place_ok": draw(st.booleans()),
                f"q__{i}__document": draw(
                    st.none() | st.just(f"01900000-0000-7000-8000-0000000002{i:02d}")
                ),
                f"q__{i}__responses": draw(st.integers(0, 1)),
                f"q__{i}__response": draw(st.sampled_from([None, "countered", "mixed"])),
                f"q__{i}__response_at": NOW - timedelta(hours=draw(st.integers(0, 100))),
            }
        )
    if draw(st.booleans()):
        facts.update(
            order(
                req__status=facts["req__status"],
                so__status=draw(st.sampled_from(["draft", "pi_issued", "confirmed"])),
                po__reviewed=draw(st.booleans()),
                po__diffs=draw(st.lists(st.sampled_from(["total", "currency"]), unique=True)),
                po__rejected=draw(st.lists(st.sampled_from(["total"]), unique=True)),
            )
        )
    return snap(**facts)


def _quotation_money(snapshot: Snapshot, item_key: str) -> tuple[Decimal | None, Any]:
    part = item_key.split(":", 1)[1]
    for i in range(int(snapshot.value("q.count") or 0)):  # type: ignore[arg-type]
        if str(snapshot.value(f"q.{i}.ref")).lower() == part:
            return snapshot.value(f"q.{i}.total"), snapshot.value(f"q.{i}.currency")  # type: ignore[return-value]
    raise AssertionError(item_key)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(snapshot=snapshots(), hours=st.integers(0, 24 * 40))
def test_ac2_candidates_stay_in_bounds(snapshot: Snapshot, hours: int) -> None:
    now = NOW + timedelta(hours=hours)
    for c in plan(snapshot, now=now):
        assert isinstance(c, ProposeApproval | AskPerson | Wait), c
        if isinstance(c, ProposeApproval):
            p = c.proposal
            assert p.action_type in ACTIONS
            if p.action_type is ActionType.SEND_DOCUMENT:
                amount, currency = _quotation_money(snapshot, c.item_key)
                assert p.money is not None
                assert (p.money.amount, p.money.currency) == (amount, currency)
                assert p.subject_type == "quotation"
            else:
                assert p.money is None


# ------------------------------------------------------------------ never automatic


@settings(max_examples=200, deadline=None)
@given(
    level=st.sampled_from(list(AutonomyLevel)),
    recipient=st.sampled_from(list(RecipientClass)),
    threshold=st.none() | st.decimals(min_value=0, max_value=1, places=2),
    confidence=st.none() | st.decimals(min_value=0, max_value=1, places=2),
    content=st.sampled_from(list(ContentProvenance)),
)
def test_ac3_quotation_never_automatic(
    level: AutonomyLevel,
    recipient: RecipientClass,
    threshold: Decimal | None,
    confidence: Decimal | None,
    content: ContentProvenance,
) -> None:
    [c] = plan(snap(**quotation()))
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.SEND_DOCUMENT
    assert p.money is not None
    action = ActionView(
        automation=AutomationKey.SALES_DESK,
        action_type=p.action_type,
        channel=p.channel.value if p.channel else None,
        party_id=p.recipient_party_id,
        money_amount=p.money.amount,
        money_currency=p.money.currency,
        trigger_provenance=c.trigger_provenance,
        content_provenance=content,
    )
    policy = PolicyView(
        automation=AutomationKey.SALES_DESK,
        action_type=ActionType.SEND_DOCUMENT,
        recipient_class=recipient,
        level=level,
        confidence_threshold=threshold,
    )
    decision = decide_route(action, policy, confidence, [], RecipientView(recipient))
    assert decision.route is ApprovalRoute.REQUIRE_APPROVAL


def test_ac3_a_pi_send_document_is_never_automatic_either() -> None:
    """The same action under the same automation, whatever record it carries."""
    for level in AutonomyLevel:
        action = ActionView(
            automation=AutomationKey.SALES_DESK,
            action_type=ActionType.SEND_DOCUMENT,
            channel="email",
            money_amount=Decimal("100"),
            money_currency="USD",
            content_provenance=ContentProvenance.TEMPLATE,
        )
        policy = PolicyView(
            automation=AutomationKey.SALES_DESK,
            action_type=ActionType.SEND_DOCUMENT,
            recipient_class=RecipientClass.CUSTOMER,
            level=level,
        )
        route = decide_route(
            action, policy, Decimal("1"), [], RecipientView(RecipientClass.CUSTOMER)
        )
        assert route.route is ApprovalRoute.REQUIRE_APPROVAL


# ------------------------------------------------------------------ fix round (review D1-D6)


def test_d1_a_rejected_clarifying_question_is_a_task_not_a_new_question() -> None:
    [c] = by_item(
        plan(snap(analysis__done=True, analysis__gaps=["quantity"], clarify__rejected=True))
    )["rfq_gaps"]
    assert isinstance(c, AskPerson)


def test_d2_a_stale_document_is_regenerated_not_sent() -> None:
    [c] = plan(snap(**quotation(q0__document_stale=True)))
    assert isinstance(c, AskPerson)
    assert "Regenerate" in c.title


def test_d3_an_emailed_quotation_is_never_proposed_again() -> None:
    snapshot = snap(**quotation(q0__emailed=True, q0__document=DOCUMENT))
    [item] = DESK.open_items(snapshot, now=NOW)
    assert item.key == "quotation_unsent:qt-26-114"
    assert "mark it sent" in item.title
    [c] = plan(snapshot)
    assert isinstance(c, AskPerson)
    assert "Mark QT-26-114 sent" in c.title


def test_d6_no_reminder_on_the_turn_of_the_send() -> None:
    """Validity under 3 days at send time: the follow-up waits a day after the send."""
    sent_at = NOW - timedelta(hours=1)
    snapshot = snap(**sent(q0__valid_until=NOW.date() + timedelta(days=2), q0__sent_at=sent_at))
    [c] = plan(snapshot)
    assert isinstance(c, Wait)
    assert c.until == sent_at + timedelta(days=1)
    [due] = plan(snapshot, now=sent_at + timedelta(days=1, minutes=1))
    assert isinstance(due, ProposeApproval)
    assert due.proposal.action_type is ActionType.SEND_REMINDER


def test_d4_validity_is_compared_with_the_utc_date() -> None:
    """Valid until 10 Dec; at 23:30 UTC on 10 Dec it is already 11 Dec in Kolkata, but Mark as
    sent (UTC date) still accepts it, so the desk does too."""
    late = datetime(2026, 12, 10, 23, 30, tzinfo=UTC)
    snapshot = snap(
        **quotation(q0__valid_until=date(2026, 12, 10)), workspace__time_zone="Asia/Kolkata"
    )
    keys = {i.key for i in DESK.open_items(snapshot, now=late)}
    assert "quotation_unsent:qt-26-114" in keys
