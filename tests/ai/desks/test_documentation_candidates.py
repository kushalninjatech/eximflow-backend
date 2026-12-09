"""The documentation desk's candidates (#80, ADR 0456): built by code, only allowed commands and
action types, recipients from master data, stable ids, and within the selector's limits."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.ai.desks.candidates import (
    AskPerson,
    CandidateType,
    ProposeApproval,
    SubmitCommand,
    Wait,
    check_plan,
)
from app.ai.desks.documentation.candidates import DRAFT_REMINDER_LEAD
from app.ai.desks.documentation.snapshot import (
    MAX_FINDINGS,
    MAX_INVOICES,
    MAX_REQUIREMENTS,
    code_key,
)
from app.core.approval_constants import AUTOMATION_ACTIONS, ActionType, AutomationKey
from app.core.constants import Channel
from app.core.desk_constants import MAX_CANDIDATES, MAX_ITEMS, Provenance
from app.schemas.approval import ProposalCreate
from tests.ai.desks.test_documentation_items import (
    BANK,
    BANK_CONTACT,
    CASES,
    CONTACT,
    CUTOFF,
    DESK,
    FORWARDER,
    INVOICE,
    NOW,
    draft_finding,
    forwarder,
    issued_lc,
    snap,
)

ALLOWED = AUTOMATION_ACTIONS[AutomationKey.DOCUMENTATION_DESK]
CODES = ["CI", "PL", "COO", "PHYTO", "INS", "DRAFT", "LC_COVER", "SDS", "HEALTH", "BC", "VGM"]


def plan(**facts: Any) -> list[CandidateType]:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    candidates = DESK.candidates(snapshot, items, now=NOW)
    check_plan(items, candidates)
    return candidates


def in_bounds(candidates: list[CandidateType]) -> None:
    for c in candidates:
        if isinstance(c, SubmitCommand):
            assert c.command in DESK.commands
        if isinstance(c, AskPerson):
            assert DESK.ask_command in DESK.commands
        if isinstance(c, ProposeApproval):
            p = c.proposal
            assert p.action_type in ALLOWED
            if p.action_type is ActionType.GOVERNMENT_FILING:
                assert p.channel is None
                assert p.recipient_party_id is None
            # A valid proposal for the runtime (the shape `ApprovalService.propose` takes).
            ProposalCreate.model_validate(
                {
                    **p.model_dump(exclude={"risk_flags", "recipient_contact_ids"}),
                    "recipient_contact_ids": list(p.recipient_contact_ids),
                    "automation": DESK.automation,
                    "desk_case_id": uuid.uuid4(),
                }
            )
        assert c.kind != "start_job"
        assert "agent" not in c.label.lower()


@st.composite
def snapshots(draw: st.DrawFn) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    codes = draw(st.lists(st.sampled_from(CODES), unique=True, max_size=len(CODES)))
    extra = [f"X{n}" for n in range(draw(st.integers(0, MAX_REQUIREMENTS - len(codes))))]
    missing = (codes + extra)[:MAX_REQUIREMENTS]
    facts["req__missing"] = missing
    facts["req__total"] = draw(st.integers(0, 30))
    for code in missing:
        k = code_key(code)
        facts[f"req__{k}__name"] = f"Document {code}"
        facts[f"req__{k}__due_at"] = draw(
            st.none() | st.integers(-10, 10).map(lambda d: NOW + timedelta(days=d))
        )
        facts[f"req__{k}__provider"] = draw(
            st.sampled_from(["us", "forwarder", "carrier", "supplier", "authority"])
        )
    facts["booking__status"] = draw(st.sampled_from(["requested", "confirmed"]))
    facts["booking__doc_cutoff"] = draw(
        st.none() | st.integers(-5, 10).map(lambda d: NOW + timedelta(days=d))
    )
    facts["booking__etd"] = draw(
        st.none() | st.integers(-5, 10).map(lambda d: NOW + timedelta(days=d))
    )
    status = draw(st.sampled_from([None, "draft", "draft_approved", "issued", "released"]))
    if status is not None:
        facts.update(
            td__present=True,
            td__type="BL",
            td__status=status,
            td__version=draw(st.integers(1, 4)),
            td__shipped_on=date(2026, 12, 5),
        )
    n = draw(st.integers(0, MAX_FINDINGS))
    facts["finding__count"] = n
    for i in range(n):
        facts[f"finding__{i}__id"] = str(uuid.UUID(int=i + 1))
        facts[f"finding__{i}__field"] = "goods.hs_code"
        facts[f"finding__{i}__reference"] = draw(st.sampled_from([None, "MASTER", "LC"]))
        facts[f"finding__{i}__expected"] = draw(st.none() | st.just("3907.40"))
        facts[f"finding__{i}__found"] = draw(st.none() | st.just("3907.30"))
        facts[f"finding__{i}__on_draft"] = draw(st.booleans())
    if draw(st.booleans()):
        facts.update(
            lc__present=True,
            lc__number=draw(st.none() | st.just("LC-1")),
            lc__expiry=date(2027, 1, 31),
            lc__presentation_days=21,
            lc__presented=draw(st.booleans()),
            lc__required=["BL", "CI"],
            docs__final=draw(st.sampled_from([[], ["BL"], ["BL", "CI"]])),
            lc__bank_set=[str(uuid.UUID(int=99))],
        )
    invoices = draw(st.integers(0, MAX_INVOICES))
    facts["invoice__count"] = invoices
    for i in range(invoices):
        facts[f"invoice__{i}__id"] = str(uuid.UUID(int=1000 + i))
        facts[f"invoice__{i}__ref"] = draw(st.none() | st.just(f"INV-{i}"))
        facts[f"invoice__{i}__handed"] = draw(st.booleans())
    for role, party, contact in (
        ("forwarder", FORWARDER, CONTACT),
        ("carrier", str(uuid.UUID(int=7)), str(uuid.UUID(int=8))),
        ("supplier", str(uuid.UUID(int=9)), None),
        ("bank", BANK, BANK_CONTACT),
    ):
        if draw(st.booleans()):
            facts[f"party__{role}__id"] = party
            facts[f"party__{role}__name"] = f"{role.title()} Ltd"
            facts[f"party__{role}__contact"] = draw(st.none() | st.just(contact))
    return facts


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(snapshots())
def test_ac2_candidates_stay_in_bounds(facts: dict[str, Any]) -> None:
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    candidates = DESK.candidates(snapshot, items, now=NOW)
    check_plan(items, candidates)
    assert len(items) <= MAX_ITEMS
    assert len(candidates) <= MAX_CANDIDATES
    assert {c.item_key for c in candidates} <= {i.key for i in items}
    in_bounds(candidates)
    # Stable ids: the same snapshot builds the same candidates.
    again = DESK.candidates(snapshot, DESK.open_items(snapshot, now=NOW), now=NOW)
    assert [c.id for c in again] == [c.id for c in candidates]


def test_correction_request_goes_to_the_forwarders_contact() -> None:
    facts = {**CASES["bl_correction_pending"][0], **forwarder()}
    [c] = plan(**facts)
    assert isinstance(c, ProposeApproval)
    p = c.proposal
    assert p.action_type is ActionType.REQUEST_AMENDMENT
    assert (p.channel, p.recipient_party_id) == (Channel.EMAIL, uuid.UUID(FORWARDER))
    assert p.recipient_contact_ids == (uuid.UUID(CONTACT),)
    assert c.label == "Send correction request to BlueWave Logistics"
    body = str(p.payload["body"])
    assert "HS code: shows 3907.30, should be 3907.40 as per our letter of credit" in body
    assert "SHP-26-0118" in str(p.payload["subject"])
    # Triggered by a value read off the forwarder's draft: the runtime flags it
    # `untrusted_context`, so a person always approves it.
    assert c.trigger_provenance is Provenance.AI_UNTRUSTED_INPUT
    in_bounds([c])


def test_without_a_contact_a_person_is_asked() -> None:
    [c] = plan(**CASES["bl_correction_pending"][0])
    assert isinstance(c, AskPerson)
    assert c.due_at == CUTOFF


def test_bl_draft_waits_then_reminds_the_forwarder() -> None:
    far = {"booking__status": "confirmed", "booking__doc_cutoff": NOW + timedelta(days=5)}
    [waiting] = plan(**far, **forwarder())
    assert isinstance(waiting, Wait)
    assert waiting.until == NOW + timedelta(days=5) - DRAFT_REMINDER_LEAD
    near = {"booking__status": "confirmed", "booking__doc_cutoff": NOW + timedelta(hours=30)}
    [remind] = plan(**near, **forwarder())
    assert isinstance(remind, ProposeApproval)
    assert remind.proposal.action_type is ActionType.SEND_REMINDER
    assert remind.proposal.recipient_party_id == uuid.UUID(FORWARDER)


def test_overdue_document_from_the_forwarder_offers_a_choice() -> None:
    facts = {**CASES["required_doc_overdue"][0], **forwarder()}
    ask, remind = plan(**facts)
    assert isinstance(ask, AskPerson)
    assert isinstance(remind, ProposeApproval)
    assert remind.proposal.action_type is ActionType.SEND_REMINDER
    # Our own document (provider `us`): only a task.
    [only] = plan(**CASES["required_doc_missing"][0], **forwarder())
    assert isinstance(only, AskPerson)
    assert only.title == "Upload or generate the Commercial invoice for SHP-26-0118"


def test_bank_set_goes_to_the_bank_when_ready() -> None:
    ready = {
        **issued_lc(),
        "lc__required": ["BL", "CI"],
        "docs__final": ["BL", "CI"],
        "lc__bank_set": [str(uuid.UUID(int=99))],
        "party__bank__id": BANK,
        "party__bank__name": "Synthetic Trade Bank",
        "party__bank__contact": BANK_CONTACT,
    }
    ask, send = plan(**ready)
    assert isinstance(ask, AskPerson)
    assert isinstance(send, ProposeApproval)
    assert send.proposal.action_type is ActionType.SEND_DOCUMENT
    assert send.proposal.payload["attachments"] == [str(uuid.UUID(int=99))]
    not_ready = {**ready, "docs__final": ["BL"]}
    assert [type(c) for c in plan(**not_ready)] == [AskPerson]


def test_handoff_and_refresh_commands() -> None:
    [handoff] = plan(**CASES["collections_handoff"][0])
    assert isinstance(handoff, SubmitCommand)
    assert handoff.command == "desk.handoff"
    assert handoff.args == {
        "subject_type": "invoice",
        "subject_id": INVOICE,
        "to_desk": "collections",
        "reason": "bl_issued",
    }
    [refresh] = plan(**CASES["requirements_stale"][0])
    assert isinstance(refresh, SubmitCommand)
    assert refresh.command == "shipment.requirements_refresh"


def test_findings_are_coded_and_a_person_reviews_them() -> None:
    [c] = plan(**draft_finding(on_draft=False))
    assert isinstance(c, AskPerson)
    assert "HS code differs from the letter of credit" in c.title
