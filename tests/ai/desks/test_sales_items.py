"""The sales desk's open items (#83, ADR 0456 "Sales desk (#83)"): one table-driven case per rule
code over synthetic snapshots, with deterministic deadlines (the follow-up in a non-UTC zone)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.ai.desks.candidates import OpenItem
from app.ai.desks.sales import SalesDesk
from app.ai.desks.sales.items import QUOTE_FOLLOW_UP_DAYS
from app.ai.desks.sales.snapshot import _clarifying, latest_revisions
from app.ai.desks.snapshot import FactValue, Snapshot, fact
from app.core.desk_constants import DeskKey, Provenance
from app.models.orders import Quotation, Requirement
from app.repositories.approval import ApprovalRepository
from app.repositories.reliability import OutboxRepository

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
CREATED = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
REQUIREMENT = uuid.UUID("01900000-0000-7000-8000-000000000083")
QUOTATION = "01900000-0000-7000-8000-0000000000e1"
BUYER = "01900000-0000-7000-8000-0000000000b1"
CONTACT = "01900000-0000-7000-8000-0000000000c1"
DOCUMENT = "01900000-0000-7000-8000-0000000000d1"
ORDER = "01900000-0000-7000-8000-0000000000f1"
PO = "01900000-0000-7000-8000-0000000000f2"
DESK = SalesDesk()


def provenance(key: str) -> Provenance:
    if key == "analysis.gaps":
        return Provenance.AI_UNTRUSTED_INPUT
    if key.startswith(("party.", "workspace.")):
        return Provenance.MASTER_DATA
    if key.endswith(("status", ".done", "priced", "margin_blocked", "place_ok", "document")):
        return Provenance.DETERMINISTIC
    return Provenance.PERSON


BASE: dict[str, FactValue] = {
    "req.ref": "ENQ-26-0042",
    "req.status": "new",
    "req.created_at": CREATED,
    "req.lines": 0,
    "req.owner": None,
    "workspace.time_zone": "UTC",
    "analysis.done": False,
    "clarify.sent_at": None,
    "clarify.replied": False,
    "clarify.pending": False,
    "clarify.rejected": False,
    "q.live": 0,
    "q.count": 0,
    "so.present": False,
    "party.buyer.id": BUYER,
    "party.buyer.name": "Rheinfeld Chemie",
    "party.buyer.contact": CONTACT,
    "party.buyer.contact_name": "Anna",
}


def snap(**facts: FactValue) -> Snapshot:
    """`a__b` in a keyword is the fact key `a.b`; `q0__x` is `q.0.x`."""
    merged = {**BASE}
    for k, v in facts.items():
        key = k.replace("q0__", "q.0.").replace("__", ".")
        merged[key] = v
    return Snapshot(
        desk=DeskKey.SALES,
        subject_type="requirement",
        subject_id=REQUIREMENT,
        taken_at=NOW,
        facts={k: fact(v, provenance(k)) for k, v in merged.items()},
    )


def quotation(**kw: FactValue) -> dict[str, Any]:
    """One live quotation, a complete sendable draft unless overridden."""
    base: dict[str, Any] = {
        "q__live": 1,
        "q__count": 1,
        "q0__id": QUOTATION,
        "q0__ref": "QT-26-114",
        "q0__revision": 1,
        "q0__status": "draft",
        "q0__lines": 2,
        "q0__priced": True,
        "q0__valid_until": date(2026, 12, 31),
        "q0__sent_at": None,
        "q0__total": Decimal("19200.0000"),
        "q0__currency": "EUR",
        "q0__margin_blocked": False,
        "q0__place_ok": True,
        "q0__document": DOCUMENT,
        "q0__document_stale": False,
        "q0__emailed": False,
        "q0__responses": 0,
        "q0__response": None,
        "q0__response_at": None,
        "req__status": "new",
        "analysis__done": True,
    }
    base.update({k.replace("q.0.", "q0__"): v for k, v in kw.items()})
    return base


def sent(**kw: FactValue) -> dict[str, Any]:
    base: dict[str, Any] = {
        "q0__status": "sent",
        "q0__sent_at": datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
        "req__status": "quoted",
    }
    return quotation(**{**base, **kw})


def order(**kw: FactValue) -> dict[str, Any]:
    base: dict[str, Any] = {
        "req__status": "won",
        "so__present": True,
        "so__id": ORDER,
        "so__ref": "SO-26-0007",
        "so__status": "draft",
        "po__present": True,
        "po__id": PO,
        "po__revision": 1,
        "po__received_at": datetime(2026, 12, 9, 15, 0, tzinfo=UTC),
        "po__reviewed": True,
        "po__diffs": [],
        "po__rejected": [],
    }
    base.update(kw)
    return base


def items(snapshot: Snapshot, now: datetime = NOW) -> dict[str, OpenItem]:
    return {i.key: i for i in DESK.open_items(snapshot, now=now)}


# (code, facts, expected key, expected deadline, waiting on)
CASES: list[tuple[str, dict[str, Any], str, datetime | None, str]] = [
    (
        "rfq_gaps",
        {"analysis__done": True, "analysis__gaps": ["quantity", "packing"]},
        "rfq_gaps",
        CREATED + timedelta(days=2),
        "person",
    ),
    (
        "clarifying_question_unanswered",
        {
            "analysis__done": True,
            "analysis__gaps": ["quantity"],
            "clarify__sent_at": datetime(2026, 12, 9, 10, 0, tzinfo=UTC),
        },
        "clarifying_question_unanswered",
        datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
        "buyer",
    ),
    (
        "quotation_to_draft",
        {"analysis__done": True},
        "quotation_to_draft",
        CREATED + timedelta(days=2),
        "person",
    ),
    (
        "quotation_draft_ready",
        quotation(q0__margin_blocked=True),
        "quotation_draft_ready:qt-26-114",
        CREATED + timedelta(days=2),
        "person",
    ),
    (
        "quotation_unsent",
        quotation(),
        "quotation_unsent:qt-26-114",
        CREATED + timedelta(days=2),
        "person",
    ),
    (
        "quotation_expiring",
        sent(q0__valid_until=date(2026, 12, 12)),
        "quotation_expiring:qt-26-114",
        datetime(2026, 12, 9, 0, 0, tzinfo=UTC),
        "buyer",
    ),
    (
        "counter_offer_open",
        sent(
            q0__responses=1,
            q0__response="countered",
            q0__response_at=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        ),
        "counter_offer_open:qt-26-114",
        datetime(2026, 12, 12, 7, 0, tzinfo=UTC),
        "person",
    ),
    (
        "po_received_to_compare",
        order(po__reviewed=False),
        "po_received_to_compare:r1",
        datetime(2026, 12, 10, 15, 0, tzinfo=UTC),
        "person",
    ),
    (
        "po_differences_open",
        order(po__diffs=["line_quantity", "total"], po__rejected=["total"]),
        "po_differences_open:r1",
        None,
        "person",
    ),
]


@pytest.mark.parametrize(
    ("code", "facts", "key", "deadline", "waiting"), CASES, ids=[c[0] for c in CASES]
)
def test_ac1_items(
    code: str, facts: dict[str, Any], key: str, deadline: datetime | None, waiting: str
) -> None:
    found = items(snap(**facts))
    assert key in found, sorted(found)
    item = found[key]
    assert item.key.split(":")[0] == code
    assert item.deadline == deadline
    assert item.waiting_on == waiting
    assert item.title
    # One item per code and record.
    assert [k for k in found if k.split(":")[0] == code] == [key]


def test_ac1_follow_up_at_midnight_in_the_workspace_zone() -> None:
    """Berlin: 18 Dec valid -> follow up from 15 Dec 00:00 CET = 14 Dec 23:00 UTC."""
    snapshot = snap(
        **sent(q0__valid_until=date(2026, 12, 18)), workspace__time_zone="Europe/Berlin"
    )
    item = items(snapshot)["quotation_expiring:qt-26-114"]
    assert item.deadline == datetime(2026, 12, 14, 23, 0, tzinfo=UTC)
    assert QUOTE_FOLLOW_UP_DAYS == 3
    assert item.title == "QT-26-114 valid until 18 Dec; no reply from Rheinfeld Chemie"
    # In summer (CEST, UTC+2) the same rule is 22:00 UTC the day before.
    summer = snap(**sent(q0__valid_until=date(2027, 7, 10)), workspace__time_zone="Europe/Berlin")
    assert items(summer)["quotation_expiring:qt-26-114"].deadline == datetime(
        2027, 7, 6, 22, 0, tzinfo=UTC
    )


def test_gaps_are_untrusted_and_the_item_says_so() -> None:
    item = items(snap(analysis__done=True, analysis__gaps=["quantity"]))["rfq_gaps"]
    assert item.provenance is Provenance.AI_UNTRUSTED_INPUT
    assert "the quantity, with its unit" in item.title


def test_no_validity_no_follow_up() -> None:
    found = items(snap(**sent(q0__valid_until=None)))
    assert not any(k.startswith("quotation_expiring") for k in found)


def test_validity_passed_no_follow_up() -> None:
    found = items(snap(**sent(q0__valid_until=date(2026, 12, 9))))
    assert not any(k.startswith("quotation_expiring") for k in found)


def test_answered_quotation_no_follow_up() -> None:
    found = items(snap(**sent(q0__responses=1, q0__response="accepted")))
    assert found == {}


def test_replied_clarifying_question_closes() -> None:
    found = items(
        snap(
            analysis__done=True,
            analysis__gaps=["quantity"],
            clarify__sent_at=datetime(2026, 12, 9, 10, 0, tzinfo=UTC),
            clarify__replied=True,
        )
    )
    assert "clarifying_question_unanswered" not in found
    assert "rfq_gaps" not in found


def test_incomplete_draft_is_still_to_draft() -> None:
    found = items(snap(**quotation(q0__priced=False)))
    assert "quotation_to_draft:qt-26-114" in found
    assert "quotation_to_draft" not in found


def test_past_validity_draft_needs_review() -> None:
    found = items(snap(**quotation(q0__valid_until=date(2026, 12, 1))))
    assert "quotation_draft_ready:qt-26-114" in found


def test_typed_enquiry_without_analysis_still_lists_the_quotation_to_draft() -> None:
    assert "quotation_to_draft" in items(snap(req__lines=1))
    assert items(snap()) == {}


@pytest.mark.parametrize("status", ["lost", "cancelled"])
def test_lost_or_cancelled_is_done(status: str) -> None:
    snapshot = snap(**quotation(req__status=status))
    assert DESK.done(snapshot)
    assert items(snapshot) == {}


def test_won_is_done_once_the_order_is_confirmed() -> None:
    open_ = snap(**order(po__reviewed=False))
    assert not DESK.done(open_)
    confirmed = snap(**order(so__status="confirmed", po__reviewed=False))
    assert DESK.done(confirmed)
    assert items(confirmed) == {}


def test_empty_snapshot_has_no_items() -> None:
    empty = Snapshot(
        desk=DeskKey.SALES, subject_type="requirement", subject_id=REQUIREMENT, taken_at=NOW
    )
    assert DESK.open_items(empty, now=NOW) == []


def _q(ref: str, revision: int, status: str, at: int) -> Quotation:
    return cast(
        Quotation,
        SimpleNamespace(
            id=uuid.uuid4(),
            ref=ref,
            revision=revision,
            status=status,
            archived_at=None,
            created_at=datetime(2026, 12, at, tzinfo=UTC),
        ),
    )


def test_a_superseded_revision_never_counts() -> None:
    r1 = _q("QT-1", 1, "superseded", 1)
    r2 = _q("QT-1", 2, "draft", 3)
    other = _q("QT-2", 1, "sent", 2)
    assert latest_revisions([r1, other, r2]) == [other, r2]


def test_colliding_numbers_fall_back_to_ids() -> None:
    facts = quotation()
    facts.update(
        {
            "q__live": 2,
            "q__count": 2,
            "q.1.id": "01900000-0000-7000-8000-0000000000e2",
            "q.1.ref": "qt 26 114",
            "q.1.revision": 1,
            "q.1.status": "draft",
            "q.1.lines": 0,
            "q.1.priced": False,
        }
    )
    snapshot = snap(**{k.replace(".", "__"): v for k, v in facts.items()})
    keys = sorted(items(snapshot))
    assert len(keys) == len(set(keys)) == 2


# ------------------------------------------------------------------ the clarifying question's state


class _Repo:
    def __init__(self, **methods: Any) -> None:
        for name, value in methods.items():
            setattr(self, name, value)


def _scope(approval: Any, outbox: Any) -> Any:
    async def get_approval(_: uuid.UUID) -> Any:
        return approval

    async def get_outbox(_: uuid.UUID) -> Any:
        return outbox

    repos = {
        ApprovalRepository: _Repo(get=get_approval),
        OutboxRepository: _Repo(get=get_outbox),
    }
    return SimpleNamespace(ctx=None, repo=lambda factory: repos[factory])


@pytest.mark.parametrize(
    ("status", "outbox", "pending", "rejected", "sent"),
    [
        ("pending", None, True, False, False),
        # Approved but queued or retrying in the outbox: still on its way, never asked again.
        ("approved", "pending", True, False, False),
        ("edited_and_approved", "dispatching", True, False, False),
        ("approved", "sent", False, False, True),
        # A person turned it down: the desk makes it a task, never a new question.
        ("rejected", None, False, True, False),
        ("cancelled", None, False, True, False),
        ("expired", None, False, False, False),
    ],
)
async def test_d1_the_analysis_question_state(
    status: str, outbox: str | None, pending: bool, rejected: bool, sent: bool
) -> None:
    at = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    approval = SimpleNamespace(
        status=status, outbox_item_id=uuid.uuid4() if outbox else None, dedupe_key=None
    )
    item = SimpleNamespace(status=outbox, sent_at=at if outbox == "sent" else None)
    req = cast(Requirement, SimpleNamespace(id=REQUIREMENT, source_message_id=None))
    facts = {"analysis.clarify_approval": fact(str(uuid.uuid4()), Provenance.DETERMINISTIC)}
    await _clarifying(_scope(approval, item), req, facts, [])
    assert facts["clarify.pending"].value is pending
    assert facts["clarify.rejected"].value is rejected
    assert facts["clarify.sent_at"].value == (at if sent else None)
