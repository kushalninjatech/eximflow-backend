"""Logistics desk candidates (#81, AC2): built by code, only the desk's commands and action types,
template wording and master-data recipients; the plan always fits `check_plan`."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from app.ai.desks.candidates import (
    AskPerson,
    CandidateType,
    ProposeApproval,
    StartJob,
    SubmitCommand,
    check_plan,
)
from app.ai.desks.logistics.desk import LogisticsDesk
from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey, may_propose
from app.schemas.approval import ProposalCreate
from tests.ai.desks.test_logistics_items import (
    BC_DOC,
    BUYER,
    BUYER_CONTACT,
    FORWARDER,
    FORWARDER_CONTACT,
    NOW,
    QUOTE,
    SHIPMENT_ID,
    SI_AT,
    SI_DOC,
    SUPPLIER,
    SUPPLIER_CONTACT,
    base,
    snapshot,
)

DESK = LogisticsDesk()
ALLOWED_ACTIONS = frozenset(
    {
        ActionType.SEND_REMINDER,
        ActionType.SEND_MESSAGE,
        ActionType.SUBMIT_SHIPPING_INSTRUCTIONS,
        ActionType.SEND_BUYER_UPDATE,
        ActionType.SELECT_FREIGHT_QUOTE,
        ActionType.APPLY_RECORD_CHANGE,
    }
)
RECIPIENTS = {FORWARDER: FORWARDER_CONTACT, BUYER: BUYER_CONTACT, SUPPLIER: SUPPLIER_CONTACT}
HEX = [uuid.UUID(int=i).hex for i in range(1, 9)]


def plan(facts: dict[str, Any], now: datetime = NOW) -> list[CandidateType]:
    snap = snapshot(facts)
    items = DESK.open_items(snap, now=now)
    candidates = DESK.candidates(snap, items, now=now)
    check_plan(items, candidates)
    return candidates


def by_label(candidates: list[CandidateType]) -> dict[str, CandidateType]:
    return {c.label: c for c in candidates}


def _template_bodies() -> list[str]:
    """The fixed opening of each message template (before its first placeholder)."""
    return [t["body"].split("{")[0] for t in copy.DESK_LOGISTICS_MESSAGES.values()]


def assert_in_bounds(candidates: list[CandidateType]) -> None:
    openings = _template_bodies()
    for c in candidates:
        assert not isinstance(c, StartJob)
        if isinstance(c, SubmitCommand):
            assert c.command in DESK.commands
            assert c.args == {"shipment_id": str(SHIPMENT_ID)}
        if isinstance(c, ProposeApproval):
            draft = c.proposal
            assert draft.action_type in ALLOWED_ACTIONS
            assert draft.action_type not in (
                ActionType.SUBMIT_BOOKING_REQUEST,
                ActionType.MOVE_MONEY,
            )
            assert may_propose(AutomationKey.LOGISTICS_DESK, draft.action_type)
            if draft.channel is not None:
                assert draft.recipient_party_id in RECIPIENTS
                assert draft.recipient_contact_ids == (RECIPIENTS[draft.recipient_party_id],)
                body = str(draft.payload["body"])
                assert any(body.startswith(o) for o in openings), body
            # What the runtime hands `ApprovalService.propose` validates.
            ProposalCreate.model_validate(
                {
                    **draft.model_dump(exclude={"risk_flags", "recipient_contact_ids"}),
                    "recipient_contact_ids": list(draft.recipient_contact_ids),
                    "automation": DESK.automation,
                    "desk_case_id": uuid.uuid4(),
                    "desk_turn_id": uuid.uuid4(),
                }
            )


_times = st.one_of(
    st.none(),
    st.datetimes(
        min_value=datetime(2026, 12, 1),  # noqa: DTZ001 - hypothesis bounds are naive
        max_value=datetime(2027, 1, 31),  # noqa: DTZ001
        timezones=st.just(UTC),
    ),
)


@st.composite
def snapshots(draw: st.DrawFn) -> dict[str, Any]:
    refs = draw(st.lists(st.sampled_from(HEX), max_size=5, unique=True))
    rolled = draw(st.lists(st.sampled_from(HEX), max_size=5, unique=True))
    facts = base(
        **{
            "shipment.ops_state": draw(st.sampled_from(["planning", "booked", "gated_in"])),
            "shipment.etd": draw(_times),
            "booking.present": draw(st.booleans()),
            "booking.confirmed": draw(st.booleans()),
            "cutoff.si": draw(_times),
            "cutoff.vgm": draw(_times),
            "cutoff.cy": draw(_times),
            "cutoff.doc": draw(_times),
            "si.sent": draw(st.booleans()),
            "si.document_id": draw(st.sampled_from([None, str(SI_DOC)])),
            "vgm.declared": draw(st.booleans()),
            "docs.open_required": draw(st.integers(0, 4)),
            "milestone.cargo_ready": draw(st.booleans()),
            "cargo.ready_date": draw(
                st.one_of(st.none(), st.dates(date(2026, 12, 1), date(2027, 1, 31)))
            ),
            "tracking.alerts_open": refs,
            "exceptions.open": refs,
            "rollovers": rolled,
            **{f"exception.{r}.kind": "eta_slip" for r in refs},
            **{f"rollover.{r}.to_etd": draw(_times) for r in rolled},
        }
    )
    if draw(st.booleans()):
        facts.update(
            {
                "quote.id": str(QUOTE),
                "quote.amount": draw(st.decimals(Decimal("1"), Decimal("99999"), places=2)),
                "quote.currency": "USD",
                "quote.provider_party_id": str(FORWARDER),
                "quote.provider_name": "BlueWave Logistics",
                "quote.lane": "INNSA-DEHAM/1x45G1",
            }
        )
    if draw(st.booleans()):
        facts.update(
            {
                "bc.document_id": str(BC_DOC),
                "bc.etd": draw(st.dates(date(2026, 12, 1), date(2027, 1, 31))),
                "bc.voyage": draw(st.sampled_from(["123W", "124E"])),
                "bc.vessel_differs": draw(st.booleans()),
            }
        )
    for role in draw(st.sets(st.sampled_from(["forwarder", "buyer", "supplier"]))):
        facts.pop(f"{role}.contact_id")
    return facts


@settings(max_examples=150, deadline=None)
@given(facts=snapshots(), hours=st.integers(-48, 24 * 40))
def test_ac2_candidates_stay_in_bounds(facts: dict[str, Any], hours: int) -> None:
    now = NOW + timedelta(hours=hours)
    candidates = plan(facts, now)
    assert_in_bounds(candidates)
    # The same snapshot gives the same candidate ids (stable across turns).
    assert [c.id for c in candidates] == [c.id for c in plan(facts, now)]


def test_rolled_container_and_si_cutoff_candidates() -> None:
    ref = HEX[0]
    facts = base(
        **{
            "cutoff.si": NOW + timedelta(hours=20),
            "rollovers": [ref],
            f"rollover.{ref}.to_etd": NOW + timedelta(days=14),
        }
    )
    found = by_label(plan(facts))
    send_si = found["Send SI to BlueWave Logistics"]
    assert isinstance(send_si, ProposeApproval)
    assert send_si.proposal.action_type is ActionType.SUBMIT_SHIPPING_INSTRUCTIONS
    assert send_si.proposal.payload["attachments"] == [str(SI_DOC)]
    update = found["Send a buyer update to Harbor Foods GmbH"]
    assert isinstance(update, ProposeApproval)
    assert update.proposal.recipient_party_id == BUYER
    assert "rolled to another sailing" in str(update.proposal.payload["body"])
    remind = found["Ask BlueWave Logistics to confirm the new sailing and cut-offs"]
    assert isinstance(remind, ProposeApproval)
    assert remind.proposal.action_type is ActionType.SEND_REMINDER
    assert remind.proposal.recipient_party_id == FORWARDER


def test_a_passed_cutoff_leaves_a_question_for_a_person() -> None:
    candidates = plan(base(**{"cutoff.si": SI_AT}), now=SI_AT + timedelta(minutes=1))
    assert [type(c) for c in candidates] == [AskPerson]
    assert candidates[0].label == copy.DESK_LOGISTICS_LABELS["ask_late"]


def test_no_si_document_or_contact_means_a_person_sends_it() -> None:
    facts = base(**{"cutoff.si": SI_AT, "si.document_id": None})
    assert [type(c) for c in plan(facts)] == [AskPerson]
    facts = base(**{"cutoff.si": SI_AT})
    facts.pop("forwarder.contact_id")
    assert [type(c) for c in plan(facts)] == [AskPerson]


def test_cheapest_quote_money_comes_from_the_record() -> None:
    facts = base(
        **{
            "booking.present": False,
            "shipment.etd": NOW + timedelta(days=5),
            "quote.id": str(QUOTE),
            "quote.amount": Decimal("1830.5000"),
            "quote.currency": "USD",
            "quote.provider_party_id": str(FORWARDER),
            "quote.provider_name": "BlueWave Logistics",
            "quote.lane": "INNSA-DEHAM/1x45G1",
        }
    )
    [ask, choose] = plan(facts)
    assert isinstance(ask, AskPerson)
    assert isinstance(choose, ProposeApproval)
    draft = choose.proposal
    assert draft.action_type is ActionType.SELECT_FREIGHT_QUOTE
    assert draft.money is not None
    assert (draft.money.amount, draft.money.currency) == (Decimal("1830.5000"), "USD")
    assert (draft.subject_type, draft.subject_id) == ("freight_quote", QUOTE)


def test_booking_confirmation_proposes_record_changes_at_the_read_version() -> None:
    facts = base(
        **{
            "bc.document_id": str(BC_DOC),
            "bc.etd": date(2026, 12, 22),
            "bc.voyage": "124E",
            "bc.vessel_differs": True,
        }
    )
    found = by_label(plan(facts))
    etd = found[copy.DESK_LOGISTICS_LABELS["apply_etd"]]
    assert isinstance(etd, ProposeApproval)
    payload = etd.proposal.payload
    assert payload["record"] == {
        "type": "shipment",
        "id": str(SHIPMENT_ID),
        "expected_version": 3,
    }
    # 22 Dec at the current ETD's local time (12:00 UTC = 17:30 at Nhava Sheva).
    assert payload["change"] == {
        "kind": "details_updated",
        "changes": {"etd": "2026-12-22T12:00:00Z"},
    }
    voyage = found[copy.DESK_LOGISTICS_LABELS["apply_voyage"]]
    assert isinstance(voyage, ProposeApproval)
    assert voyage.proposal.payload["change"]["changes"] == {"voyage_no": "124E"}  # type: ignore[index,call-overload]
    vessel = found[copy.DESK_LOGISTICS_LABELS["ask_vessel"]]
    assert isinstance(vessel, AskPerson)
    for c in (etd, voyage, vessel):
        assert c.trigger_provenance.value == "ai_untrusted_input"


def test_tracking_alert_refreshes_risk_or_asks() -> None:
    found = plan(base(**{"tracking.alerts_open": [HEX[0]]}))
    assert [type(c) for c in found] == [SubmitCommand, AskPerson]
    command = found[0]
    assert isinstance(command, SubmitCommand)
    assert command.command == "shipment.risk_refresh"
