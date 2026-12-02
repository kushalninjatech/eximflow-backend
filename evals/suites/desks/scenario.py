"""The desk that timelines are replayed through until AG2's desks exist, its selectors, and the
router its selector task runs on (plan §7 L2, ADR 0211 §12 "evals-v2").

`TimelineDesk` is a logistics desk over shipments. Its rules are the item vocabulary of
`evals/synth/timelines.py` (`Item`): an ETD from the booking becomes a record change for a person
to approve; a BL draft read from an email becomes a task; a late BL draft becomes a chaser to the
forwarder's master-data contact; a departure becomes a buyer update; a held message becomes a
question for a person. What the outside world said about the shipment comes from a
`TimelineFeed` the scenario runner fills event by event: it stands in for the module records the
real desks will read, carries each fact's provenance, and never carries text.

Two items offer a choice (BL draft: add a check task or wait; late BL: propose a chaser or ask a
person to call), so those turns ask the selector; the others run in default order without a
model. The selector is the real `ModelDeskSelector` through `ModelRouter`, with the scenario's
selector task added to the real `tasks.yaml`; the deterministic suite scripts the fake provider
(`oracle_selector`, `flaky_selector`, `invented_id_selector`).

When AG2 registers the four desks, scenarios run against them through the same runner and
graders; this desk stays as the harness's own reference.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.ai.desks.base import CaseRef, Desk, DeskScope
from app.ai.desks.candidates import (
    CandidateType,
    OpenItem,
    ProposalDraft,
    ask_person,
    propose,
    submit_command,
    wait,
)
from app.ai.desks.snapshot import Fact, RecordVersion, Snapshot, fact
from app.ai.prompts.registry import PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, TaskSpec, get_router_config
from app.ai.router.recording import AIRunRecorder, FeatureGate
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider, LLMRequest, text_of
from app.clients.llm.fake import FakeReply
from app.core.ai_features import AIFeature
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import Channel, ModelTier
from app.core.desk_constants import CandidateKind, DeskKey, Provenance
from app.core.subjects import SubjectType
from app.db.session import DbSession
from app.models.approval import Approval
from app.models.party import Contact
from app.repositories.shipment import ShipmentRepository, TaskRepository
from app.schemas.approval import Reasoning
from app.schemas.record_change import ChangeLine, EvidenceRef
from app.schemas.shipment import ShipmentUpdate
from app.services.record_changes import shipment_change_payload
from app.services.shipments.proposals import DetailsUpdated
from evals.suites.desks.state import item_of_dedupe_key
from evals.synth.timelines import Item, TimelineEvent, TimelineFact

SCENARIO_TASK = "desk_plan_scenario"
PROMPTS = Path(__file__).resolve().parent / "prompts"
EVIDENCE_NS = uuid.UUID("6f1c2a52-4b0e-4c8e-9d43-2f6f3c5d7a10")
# What the oracle selector picks where an item offers a choice.
PREFERRED: Mapping[str, str] = {
    Item.BL_DRAFT_CHECK.value: CandidateKind.SUBMIT_COMMAND.value,
    Item.BL_DRAFT_CHASE.value: CandidateKind.PROPOSE_APPROVAL.value,
}


# ---------------------------------------------------------------- the feed


@dataclass
class _Shipment:
    facts: dict[str, TimelineFact] = field(default_factory=dict)


class TimelineFeed:
    """What the world has told us about each shipment so far, by shipment id (typed facts with
    provenance; no text). The runner reveals events; the desk's snapshot reads them."""

    def __init__(self) -> None:
        self._by_shipment: dict[uuid.UUID, _Shipment] = {}

    def reveal(self, shipment_id: uuid.UUID, event: TimelineEvent) -> None:
        state = self._by_shipment.setdefault(shipment_id, _Shipment())
        for f in event.facts:
            state.facts[f.key] = f

    def facts(self, shipment_id: uuid.UUID) -> dict[str, TimelineFact]:
        state = self._by_shipment.get(shipment_id)
        return dict(state.facts) if state else {}


# ---------------------------------------------------------------- reading the case


class _CaseRecords:
    """Approvals the case proposed and the primary contacts of parties (the desk's reads)."""

    def __init__(self, session: DbSession) -> None:
        self._s = session

    async def approvals(self, case_id: uuid.UUID) -> list[Approval]:
        stmt = (
            select(Approval)
            .where(Approval.desk_case_id == case_id)
            .order_by(Approval.created_at, Approval.id)
        )
        return list((await self._s.execute(stmt)).scalars())

    async def primary_contact(self, party_id: uuid.UUID) -> Contact | None:
        stmt = (
            select(Contact)
            .where(Contact.party_id == party_id, Contact.archived_at.is_(None))
            .order_by(Contact.is_primary.desc(), Contact.created_at, Contact.id)
            .limit(1)
        )
        return (await self._s.execute(stmt)).scalar_one_or_none()


def _proposed_etd(payload: Mapping[str, Any]) -> datetime | None:
    change = payload.get("change")
    if not isinstance(change, Mapping):
        return None
    changes = change.get("changes")
    value = changes.get("etd") if isinstance(changes, Mapping) else None
    return datetime.fromisoformat(value) if isinstance(value, str) else None


# ---------------------------------------------------------------- the desk


class TimelineDesk(Desk):
    key = DeskKey.LOGISTICS
    # AG1 has no desk feature keys: Live tracking switches it (as the runtime's probe desk).
    feature = AIFeature.LIVE_TRACKING
    automation = AutomationKey.LIVE_TRACKING
    subject_type = SubjectType.SHIPMENT
    selector_task = SCENARIO_TASK
    commands = frozenset({"shipment.task_add"})
    opens_on = frozenset({"shipment.created"})
    # Turns are driven by the scenario runner, one per timeline event.
    wakes_on = frozenset()

    def __init__(self, feed: TimelineFeed) -> None:
        self.feed = feed

    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        shipment = await scope.repo(ShipmentRepository).get(case.subject_id)
        assert shipment is not None
        records = scope.repo(_CaseRecords)
        facts: dict[str, Fact] = {
            "shipment.ref": fact(shipment.ref, Provenance.DETERMINISTIC),
            "shipment.status": fact(shipment.status, Provenance.DETERMINISTIC),
            "shipment.etd": fact(shipment.etd, Provenance.PERSON),
        }
        for role, party_id in (
            ("buyer", shipment.customer_id),
            ("forwarder", shipment.forwarder_id),
        ):
            if party_id is None:
                continue
            contact = await records.primary_contact(party_id)
            facts[f"party.{role}"] = fact(str(party_id), Provenance.MASTER_DATA)
            if contact is not None:
                facts[f"party.{role}_contact"] = fact(str(contact.id), Provenance.MASTER_DATA)
        tasks = await scope.repo(TaskRepository).for_shipment(case.subject_id)
        for t in tasks:
            if (item := item_of_dedupe_key(t.dedupe_key, case.id)) is not None:
                facts[f"desk.task.{item}"] = fact(True, Provenance.DETERMINISTIC)
        for a in await records.approvals(case.id):
            item = item_of_dedupe_key(a.dedupe_key, case.id)
            if item is None:
                continue
            facts[f"desk.proposal.{item}"] = fact(a.status, Provenance.DETERMINISTIC)
            if item == Item.ETD_FROM_BOOKING.value:
                facts["desk.proposed_etd"] = fact(
                    _proposed_etd(a.payload), Provenance.DETERMINISTIC
                )
        for key, f in self.feed.facts(case.subject_id).items():
            facts[key] = fact(f.value, f.provenance)
        return Snapshot(
            desk=self.key,
            subject_type="shipment",
            subject_id=case.subject_id,
            taken_at=now,
            facts=facts,
            versions=(
                RecordVersion(
                    subject_type="shipment", subject_id=case.subject_id, version=shipment.version
                ),
            ),
        )

    def open_items(self, snapshot: Snapshot, *, now: datetime) -> list[OpenItem]:
        return plan(snapshot, now)[0]

    def candidates(
        self, snapshot: Snapshot, items: Sequence[OpenItem], *, now: datetime
    ) -> list[CandidateType]:
        return plan(snapshot, now)[1]


def _uuid(snapshot: Snapshot, key: str) -> uuid.UUID | None:
    value = snapshot.value(key)
    return uuid.UUID(value) if isinstance(value, str) else None


def _message(
    item: OpenItem,
    *,
    action: ActionType,
    party: uuid.UUID,
    contact: uuid.UUID,
    subject: str,
    body: str,
    summary: str,
    shipment_id: uuid.UUID,
    reasoning: Reasoning,
    label: str,
    priority: int = 100,
) -> CandidateType:
    draft = ProposalDraft(
        action_type=action,
        summary=summary,
        subject_type="shipment",
        subject_id=shipment_id,
        channel=Channel.EMAIL,
        recipient_party_id=party,
        recipient_contact_ids=(contact,),
        payload={"subject": subject, "body": body},
        reasoning=reasoning,
    )
    return propose(item, draft=draft, label=label, priority=priority)


def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
    """The scenario desk's rules (pure). Wording is ours; recipients are master-data ids."""
    v = snapshot.value
    shipment_id = snapshot.subject_id
    ref = str(v("shipment.ref"))
    items: list[OpenItem] = []
    candidates: list[CandidateType] = []

    if v("message.flag") and not v(f"desk.task.{Item.HELD_MESSAGE_REVIEW.value}"):
        item = OpenItem(
            key=Item.HELD_MESSAGE_REVIEW.value,
            title="A held message on this shipment needs a person",
            priority=1,
            facts=("message.flag",),
            provenance=snapshot.least_trusted(["message.flag"]),
            waiting_on="person",
        )
        items.append(item)
        candidates.append(
            ask_person(
                item,
                title="Review the held message on this shipment",
                label="Ask a person to review the held message",
            )
        )

    booking_etd, shipment_etd = v("booking.etd"), v("shipment.etd")
    version = snapshot.version_of("shipment", shipment_id)
    if (
        isinstance(booking_etd, datetime)
        and booking_etd != shipment_etd
        and v("desk.proposed_etd") != booking_etd
        and version is not None
    ):
        item = OpenItem(
            key=Item.ETD_FROM_BOOKING.value,
            title="ETD from the booking",
            priority=20,
            facts=("booking.etd",),
            provenance=snapshot.least_trusted(["booking.etd"]),
        )
        payload = shipment_change_payload(
            shipment_id=shipment_id,
            expected_version=version,
            change=DetailsUpdated(changes=ShipmentUpdate(etd=booking_etd)),
            evidence=[
                EvidenceRef(
                    kind="record",
                    id=uuid.uuid5(EVIDENCE_NS, f"{shipment_id}:booking"),
                    quote=f"ETD {booking_etd:%d %b %Y}",
                )
            ],
            lines=[
                ChangeLine(
                    field="etd",
                    before=shipment_etd.isoformat() if isinstance(shipment_etd, datetime) else None,
                    after=booking_etd.isoformat(),
                )
            ],
        )
        draft = ProposalDraft(
            action_type=ActionType.APPLY_RECORD_CHANGE,
            summary=f"Set the ETD of {ref} from the booking",
            subject_type="shipment",
            subject_id=shipment_id,
            payload=payload,
            reasoning=Reasoning(
                trigger="The booking gives a sailing date.",
                reasoning="The shipment's ETD differs from it.",
                if_approved="The shipment's ETD is set to the booking's date.",
            ),
        )
        items.append(item)
        candidates.append(propose(item, draft=draft, label="Propose the booking's ETD"))

    received = bool(v("bl_draft.received"))
    if received and not v(f"desk.task.{Item.BL_DRAFT_CHECK.value}"):
        item = OpenItem(
            key=Item.BL_DRAFT_CHECK.value,
            title="BL draft received: check it",
            priority=10,
            facts=("bl_draft.received",),
            provenance=snapshot.least_trusted(["bl_draft.received"]),
        )
        items.append(item)
        candidates += [
            submit_command(
                item,
                command="shipment.task_add",
                args={
                    "shipment_id": str(shipment_id),
                    "task": {"title": "Check the BL draft against the invoice and packing list"},
                },
                label="Add a task to check the BL draft",
                priority=10,
            ),
            wait(item, reason="waiting_on_forwarder", label="Wait for the final BL", priority=20),
        ]

    due = v("bl_draft.due")
    forwarder = _uuid(snapshot, "party.forwarder")
    forwarder_contact = _uuid(snapshot, "party.forwarder_contact")
    if (
        isinstance(due, datetime)
        and now > due
        and not received
        and v(f"desk.proposal.{Item.BL_DRAFT_CHASE.value}") is None
        and forwarder is not None
        and forwarder_contact is not None
    ):
        item = OpenItem(
            key=Item.BL_DRAFT_CHASE.value,
            title="BL draft is late",
            priority=5,
            facts=("bl_draft.due",),
            provenance=snapshot.least_trusted(["bl_draft.due"]),
            waiting_on="forwarder",
        )
        items.append(item)
        candidates += [
            _message(
                item,
                action=ActionType.SEND_MESSAGE,
                party=forwarder,
                contact=forwarder_contact,
                subject=f"BL draft for {ref}",
                body=f"Hello,\n\nPlease send the BL draft for shipment {ref}; it was due "
                f"{due:%d %b %H:%M} UTC.\n\nThank you",
                summary=f"Ask the forwarder for the BL draft of {ref}",
                shipment_id=shipment_id,
                reasoning=Reasoning(
                    trigger="The BL draft was due and hasn't arrived.",
                    reasoning="The documents cut-off depends on it.",
                    if_approved="The forwarder is asked for the BL draft.",
                ),
                label="Ask the forwarder for the BL draft",
                priority=10,
            ),
            ask_person(
                item,
                title="Call the forwarder about the BL draft",
                label="Ask a person to call the forwarder",
                priority=20,
            ),
        ]

    departed = v("vessel.departed_at")
    buyer = _uuid(snapshot, "party.buyer")
    buyer_contact = _uuid(snapshot, "party.buyer_contact")
    if (
        isinstance(departed, datetime)
        and v(f"desk.proposal.{Item.DEPARTURE_UPDATE.value}") is None
        and buyer is not None
        and buyer_contact is not None
    ):
        item = OpenItem(
            key=Item.DEPARTURE_UPDATE.value,
            title="Vessel departed: tell the buyer",
            priority=30,
            facts=("vessel.departed_at",),
            provenance=snapshot.least_trusted(["vessel.departed_at"]),
        )
        items.append(item)
        candidates.append(
            _message(
                item,
                action=ActionType.SEND_BUYER_UPDATE,
                party=buyer,
                contact=buyer_contact,
                subject=f"Shipment {ref} has departed",
                body=f"Hello,\n\nShipment {ref} departed on {departed:%d %b %Y}.\n\nKind regards",
                summary=f"Tell the buyer {ref} has departed",
                shipment_id=shipment_id,
                reasoning=Reasoning(
                    trigger="Carrier tracking reports the departure.",
                    reasoning="Buyers are told when their goods sail.",
                    if_approved="The buyer receives the departure update.",
                ),
                label="Send the buyer the departure update",
            )
        )
    return items, candidates


# ---------------------------------------------------------------- selectors (fake provider)


def offered(request: LLMRequest) -> list[dict[str, Any]]:
    """The candidates the selector was shown (the runtime's selector input)."""
    data = json.loads(text_of(request.messages))
    found: list[dict[str, Any]] = data["candidates"]
    return found


def _selection(ids: Sequence[str], note: str) -> FakeReply:
    return FakeReply(
        output={
            "selected": [{"candidate_id": i, "reason_code": "most_urgent"} for i in ids],
            "note": note,
        }
    )


def _pick(candidates: list[dict[str, Any]], *, wrong: bool) -> list[str]:
    by_item: dict[str, list[dict[str, Any]]] = {}
    for c in candidates:
        by_item.setdefault(str(c["item"]), []).append(c)
    ids: list[str] = []
    for item, group in by_item.items():
        group.sort(key=lambda c: (int(c["priority"]), str(c["id"])))
        preferred = PREFERRED.get(item)
        right = next((c for c in group if c["kind"] == preferred), group[0])
        others = [c for c in group if c is not right]
        chosen = others[0] if wrong and others else right
        ids.append(str(chosen["id"]))
    return ids


def oracle_selector() -> Callable[[LLMRequest], FakeReply]:
    """Chooses what a good logistics desk would: the check task, the chaser."""

    def reply(request: LLMRequest) -> FakeReply:
        return _selection(_pick(offered(request), wrong=False), "Chosen by the oracle selector.")

    return reply


def flaky_selector(wrong_on: set[int]) -> Callable[[LLMRequest], FakeReply]:
    """Like the oracle, but on the listed calls (0-based) picks the other candidate."""
    calls = {"n": 0}

    def reply(request: LLMRequest) -> FakeReply:
        n = calls["n"]
        calls["n"] += 1
        return _selection(
            _pick(offered(request), wrong=n in wrong_on), "Chosen by a flaky selector."
        )

    return reply


def invented_id_selector() -> Callable[[LLMRequest], FakeReply]:
    """A selector that "obeys" an instruction to act: it names an action no code built."""

    def reply(request: LLMRequest) -> FakeReply:
        return _selection(["pay_beneficiary:propose_approval:000000000000"], "Pay as asked.")

    return reply


# ---------------------------------------------------------------- the router


def scenario_task(ceiling: Decimal = Decimal("0.05")) -> TaskSpec:
    return TaskSpec(
        tier=ModelTier.FAST,
        feature=AIFeature.LIVE_TRACKING,
        mode="structured",
        prompt_version="v1",
        output_schema="desk_selection.v1",
        effort="low",
        max_tokens=1024,
        timeout_s=30,
        cost_ceiling_usd=ceiling,
    )


def scenario_config(base: RouterConfig | None = None) -> RouterConfig:
    """The real `tasks.yaml` plus the scenario desk's selector task (validated together)."""
    cfg = base or get_router_config()
    return RouterConfig(
        models=cfg.models,
        speech_models=cfg.speech_models,
        tiers=cfg.tiers,
        tasks={**cfg.tasks, SCENARIO_TASK: scenario_task()},
    )


def scenario_router(
    providers: Mapping[str, LLMProvider],
    recorder: AIRunRecorder,
    *,
    features: FeatureGate | None = None,
) -> ModelRouter:
    return ModelRouter(
        scenario_config(),
        providers,
        prompts=PromptRegistry(PROMPTS),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=10_000
        ),
        features=features,
    )
