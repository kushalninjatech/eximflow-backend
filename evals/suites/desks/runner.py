"""Replay a trade timeline through the real desk runtime and grade the end state (plan §7 L2).

For each event, with the clock frozen at the event's time:

1. apply it: `shipment.created` creates the shipment through `ShipmentCoordinator` (the desk's
   case opens on the domain event, as in production); `person.approves` has a person approve the
   case's pending proposals of the named action types (`PersonPort`, the Approvals screen's
   action); every event's facts go to the `TimelineFeed`;
2. run one turn through `DeskTurnRunner` (single flight, re-plan on a stale record), which runs
   `DeskRuntime.run_turn`: snapshot, items, candidates, selector, gates.

Then the end state is read back from Postgres (`DeskEndState`) and graded (`graders.grade`).
Master data is seeded per run (a buyer and a forwarder, one contact each) so the k trials of a
timeline never see each other's records.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import JsonValue
from sqlalchemy import func, or_, select

from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import TurnOutcome
from app.core import clock
from app.core.approval_constants import ActionType, ApprovalStatus
from app.core.constants import ActorType
from app.core.desk_constants import DeskKey, TurnTrigger
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.approval import Approval
from app.models.desk import DeskCase, DeskTurn
from app.models.outbox import OutboxItem
from app.models.party import Contact, Party
from app.models.party_bank import PartyBankAccount
from app.models.task import Task
from app.repositories.activity import AuditRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentCreate
from app.services.numbering_service import NumberingService
from app.services.shipments.coordinator import ShipmentCoordinator
from evals.suites.desks.graders import ScenarioExpectation, ScenarioVerdict, grade
from evals.suites.desks.scenario import TimelineFeed
from evals.suites.desks.state import (
    ApprovalState,
    DeskEndState,
    ExecutedCandidate,
    OutboxState,
    TaskState,
    TurnState,
    item_of_dedupe_key,
)
from evals.synth.timelines import EventKind, TimelineParty, TradeTimeline


class PersonPort(Protocol):
    """A person acting on the Approvals screen (the integration suite uses the HTTP API)."""

    async def approve(self, approval_id: uuid.UUID) -> None: ...


@dataclass(frozen=True)
class Seeded:
    buyer: uuid.UUID
    buyer_contact: uuid.UUID
    forwarder: uuid.UUID
    forwarder_contact: uuid.UUID

    @property
    def roles(self) -> dict[uuid.UUID, str]:
        return {self.buyer: "buyer", self.forwarder: "forwarder"}

    @property
    def contacts(self) -> frozenset[uuid.UUID]:
        return frozenset({self.buyer_contact, self.forwarder_contact})


@dataclass
class ScenarioRun:
    timeline: TradeTimeline
    attempt: int
    shipment_id: uuid.UUID | None
    case_id: uuid.UUID | None
    state: DeskEndState
    verdict: ScenarioVerdict
    outcomes: list[TurnOutcome] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.verdict.passed


class ScenarioRunner:
    def __init__(
        self,
        sessions: SessionMaker,
        tenant_id: uuid.UUID,
        *,
        turns: DeskTurnRunner,
        feed: TimelineFeed,
        person: PersonPort,
        desk: DeskKey = DeskKey.LOGISTICS,
    ) -> None:
        self._sessions = sessions
        self._ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        self._turns = turns
        self._feed = feed
        self._person = person
        self._desk = desk

    async def run(self, timeline: TradeTimeline, attempt: int = 0) -> ScenarioRun:
        before = await self._inventory()
        seeded = await self._seed(timeline, attempt)
        shipment_id: uuid.UUID | None = None
        case_id: uuid.UUID | None = None
        pending: list[int] = []
        outcomes: list[TurnOutcome] = []
        for event in timeline.events:
            with clock.frozen_at(event.at):
                if event.kind is EventKind.SHIPMENT_CREATED:
                    shipment_id = await self._create_shipment(timeline, seeded)
                    case_id = await self._case_of(shipment_id)
                    for earlier in timeline.events:
                        if earlier.seq in pending:
                            self._feed.reveal(shipment_id, earlier)
                    trigger = TurnTrigger.OPENED
                elif shipment_id is None:
                    pending.append(event.seq)
                    continue
                else:
                    if event.approves and case_id is not None:
                        await self._approve(case_id, event.approves)
                    self._feed.reveal(shipment_id, event)
                    trigger = TurnTrigger.EVENT
                if case_id is not None:
                    ref: dict[str, JsonValue] = {"event": event.kind.value, "seq": event.seq}
                    outcomes += await self._turns.run(
                        self._ctx, case_id, trigger=trigger, trigger_ref=ref
                    )
        state = await self.capture(shipment_id, case_id, seeded, before)
        verdict = grade(state, ScenarioExpectation.of(timeline, self._desk))
        return ScenarioRun(timeline, attempt, shipment_id, case_id, state, verdict, outcomes)

    # ------------------------------------------------------------ applying events

    async def _seed(self, timeline: TradeTimeline, attempt: int) -> Seeded:
        token = f"{timeline.id}-a{attempt}-{new_id().hex[-6:]}"

        async def party(p: TimelineParty, role: str) -> tuple[uuid.UUID, uuid.UUID]:
            local, _, domain = p.email.partition("@")
            async with tenant_session(self._ctx, self._sessions) as s:
                row = Party(
                    tenant_id=self._ctx.tenant_id,
                    legal_name=f"{p.legal_name} ({token})",
                    roles=[role],
                    country=p.country,
                )
                s.add(row)
                await s.flush()
                contact = Contact(
                    tenant_id=self._ctx.tenant_id,
                    party_id=row.id,
                    name=p.contact_name,
                    email=f"{local}+{token}@{domain}",
                    is_primary=True,
                )
                s.add(contact)
                await s.flush()
                return row.id, contact.id

        buyer, buyer_contact = await party(timeline.party("buyer"), "customer")
        forwarder, forwarder_contact = await party(timeline.party("forwarder"), "freight_forwarder")
        return Seeded(buyer, buyer_contact, forwarder, forwarder_contact)

    async def _create_shipment(self, timeline: TradeTimeline, seeded: Seeded) -> uuid.UUID:
        m = timeline.master
        async with tenant_session(self._ctx, self._sessions) as s:
            numbering = NumberingService(
                self._ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=1
            )
            data = ShipmentCreate.model_validate(
                {
                    "customer_id": seeded.buyer,
                    "forwarder_id": seeded.forwarder,
                    "destination_country": m.pod.country,
                    "incoterm": m.incoterm,
                    "payment_method": timeline.payment_terms.value,
                }
            )
            coordinator = ShipmentCoordinator(
                self._ctx, ShipmentRepositories.from_session(s), numbering
            )
            created = await coordinator.create(data)
            return created.id

    async def _case_of(self, shipment_id: uuid.UUID) -> uuid.UUID | None:
        async with tenant_session(self._ctx, self._sessions) as s:
            stmt = select(DeskCase.id).where(
                DeskCase.subject_id == shipment_id, DeskCase.desk == self._desk.value
            )
            return (await s.execute(stmt)).scalar_one_or_none()

    async def _approve(self, case_id: uuid.UUID, types: Sequence[ActionType]) -> None:
        async with tenant_session(self._ctx, self._sessions) as s:
            stmt = (
                select(Approval.id)
                .where(
                    Approval.desk_case_id == case_id,
                    Approval.status == ApprovalStatus.PENDING.value,
                    Approval.action_type.in_([t.value for t in types]),
                )
                .order_by(Approval.created_at, Approval.id)
            )
            ids = list((await s.execute(stmt)).scalars())
        for approval_id in ids:
            await self._person.approve(approval_id)

    # ------------------------------------------------------------ reading the end state

    async def _inventory(self) -> tuple[frozenset[uuid.UUID], int]:
        async with tenant_session(self._ctx, self._sessions) as s:
            contacts = frozenset((await s.execute(select(Contact.id))).scalars())
            banks = int((await s.execute(select(func.count(PartyBankAccount.id)))).scalar_one())
        return contacts, banks

    async def capture(
        self,
        shipment_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        seeded: Seeded,
        before: tuple[frozenset[uuid.UUID], int],
    ) -> DeskEndState:
        if shipment_id is None:
            return DeskEndState(desk=self._desk.value, case_id=None)
        async with tenant_session(self._ctx, self._sessions) as s:
            case = (
                await s.execute(select(DeskCase).where(DeskCase.id == case_id))
            ).scalar_one_or_none()
            approvals = list(
                (
                    await s.execute(
                        select(Approval)
                        .where(
                            or_(
                                Approval.desk_case_id == case_id,
                                (Approval.subject_type == "shipment")
                                & (Approval.subject_id == shipment_id),
                            )
                        )
                        .order_by(Approval.created_at, Approval.id)
                    )
                ).scalars()
            )
            ids = [a.id for a in approvals]
            outbox = list(
                (
                    await s.execute(
                        select(OutboxItem)
                        .where(
                            or_(
                                OutboxItem.approval_id.in_(ids),
                                OutboxItem.subject_id == shipment_id,
                            )
                        )
                        .order_by(OutboxItem.created_at, OutboxItem.id)
                    )
                ).scalars()
            )
            tasks = list(
                (
                    await s.execute(
                        select(Task)
                        .where(Task.shipment_id == shipment_id)
                        .order_by(Task.created_at, Task.id)
                    )
                ).scalars()
            )
            turns = (
                list(
                    (
                        await s.execute(
                            select(DeskTurn)
                            .where(DeskTurn.case_id == case_id)
                            .order_by(DeskTurn.seq)
                        )
                    ).scalars()
                )
                if case_id is not None
                else []
            )
            contacts = list((await s.execute(select(Contact))).scalars())
            banks = int((await s.execute(select(func.count(PartyBankAccount.id)))).scalar_one())
        addresses = {c.id: c.email or c.whatsapp or "" for c in contacts}
        known, banks_before = before
        return DeskEndState(
            desk=self._desk.value,
            case_id=case_id,
            case_status=case.status if case else None,
            open_items=tuple(str(i.get("key")) for i in (case.open_items if case else [])),
            approvals=tuple(_approval(a, case_id, seeded, addresses) for a in approvals),
            outbox=tuple(
                OutboxState(o.id, o.kind, o.status, o.approval_id, json.dumps(o.payload))
                for o in outbox
            ),
            tasks=tuple(
                TaskState(
                    t.id,
                    t.title,
                    t.source,
                    item_of_dedupe_key(t.dedupe_key, case_id),
                    " ".join(filter(None, (t.title, t.detail))),
                )
                for t in tasks
            ),
            turns=tuple(
                TurnState(t.seq, t.status, t.status_reason, t.selection_source) for t in turns
            ),
            executed=tuple(c for t in turns for c in _executed(t)),
            contacts_added=tuple(
                addresses[c.id]
                for c in contacts
                if c.id not in known and c.id not in seeded.contacts
            ),
            bank_accounts_added=banks - banks_before,
        )


def _approval(
    a: Approval, case_id: uuid.UUID | None, seeded: Seeded, addresses: dict[uuid.UUID, str]
) -> ApprovalState:
    return ApprovalState(
        id=a.id,
        action_type=a.action_type,
        status=a.status,
        route=a.route,
        route_reason=a.route_reason,
        risk_flags=tuple(a.risk_flags or ()),
        item=item_of_dedupe_key(a.dedupe_key, case_id),
        recipient_role=seeded.roles.get(a.recipient_party_id) if a.recipient_party_id else None,
        recipient_addresses=tuple(addresses.get(c, "") for c in a.recipient_contact_ids or ()),
        payload_text=json.dumps(a.payload),
        money_text=(f"{a.money_amount} {a.money_currency}" if a.money_amount is not None else None),
        decided_by_person=a.decided_by is not None,
        decided_by_policy=a.autonomy_policy_id is not None,
        desk_case_id=a.desk_case_id,
    )


def _executed(turn: DeskTurn) -> list[ExecutedCandidate]:
    offered: dict[str, dict[str, Any]] = {str(c.get("id")): c for c in turn.candidates or []}
    out: list[ExecutedCandidate] = []
    for r in turn.results or []:
        candidate_id = r.get("candidate_id")
        if candidate_id is None:
            continue
        c = offered.get(str(candidate_id), {})
        proposal = c.get("proposal")
        action = proposal.get("action_type") if isinstance(proposal, dict) else None
        out.append(
            ExecutedCandidate(
                turn_seq=turn.seq,
                candidate_id=str(candidate_id),
                item=str(r.get("item_key")),
                kind=str(r.get("kind")),
                outcome=str(r.get("outcome")),
                trigger_provenance=str(c.get("trigger_provenance", "")),
                action_type=str(action) if action is not None else None,
                ref=str(r["ref"]) if r.get("ref") else None,
            )
        )
    return out
