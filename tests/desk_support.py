"""A test-only desk and selector helpers for the desk runtime (ADR 0211).

`ProbeDesk` is a desk on shipments under the Logistics key, switched by Live tracking (AG1 has no
desk feature keys; AG2 adds them). Its plan is a function of the snapshot, so each test scripts
the items and candidates it needs. The default plan, `five_steps`, offers two task candidates for
the next of five steps, so every turn asks the selector.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.ai.desks.base import CaseRef, Desk, DeskScope, LinkSpec
from app.ai.desks.candidates import (
    CandidateType,
    OpenItem,
    ProposalDraft,
    ask_person,
    propose,
    submit_command,
    wait,
)
from app.ai.desks.snapshot import RecordVersion, Snapshot, fact
from app.ai.prompts.registry import PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import AIRunRecorder, FeatureGate
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest
from app.clients.llm.fake import FakeLLMProvider, FakeReply
from app.clients.llmtrace.fake import RecordingTracer
from app.core.ai_features import AIFeature
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import ModelTier
from app.core.desk_constants import DeskKey, Provenance
from app.core.subjects import SubjectType
from app.repositories.shipment import ShipmentRepository, TaskRepository
from app.schemas.approval import Reasoning
from app.schemas.record_change import ChangeLine, EvidenceRef
from app.schemas.shipment import ShipmentUpdate
from app.services.record_changes import shipment_change_payload
from app.services.shipments.proposals import DetailsUpdated
from tests.ai.conftest import config, task

PROMPTS = Path(__file__).parent / "fixtures" / "desk_prompts"
PROBE_TASK = "desk_plan_probe"
SHIPMENT_COMMANDS = frozenset(
    {
        "shipment.task_add",
        "shipment.task_update",
        "shipment.risk_refresh",
        "shipment.requirements_refresh",
    }
)

Plan = Callable[[Snapshot, datetime], tuple[list[OpenItem], list[CandidateType]]]


def _shipment(snapshot: Snapshot) -> uuid.UUID:
    return snapshot.subject_id


def five_steps(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
    """Step n (1..5) is open until the desk has added n tasks; plan A or plan B adds it."""
    added = snapshot.value("desk.tasks_added")
    assert isinstance(added, int)
    if added >= 5:
        return [], []
    n = added + 1
    # The deadline is the next planned look: each turn wakes the case again in an hour.
    item = OpenItem(
        key=f"step_{n}", title=f"Step {n}", priority=10, deadline=now + timedelta(hours=1)
    )
    shipment = str(_shipment(snapshot))
    candidates: list[CandidateType] = [
        submit_command(
            item,
            command="shipment.task_add",
            args={"shipment_id": shipment, "task": {"title": f"Step {n}: plan {p}"}},
            label=f"Add the step {n} task, plan {p}",
            priority=prio,
        )
        for p, prio in (("A", 10), ("B", 20))
    ]
    return [item], candidates


def one_task(title: str = "Check the booking") -> Plan:
    """One item with one candidate: taken in default order, no model call."""

    def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
        if snapshot.value("desk.tasks_added") != 0:
            return [], []
        item = OpenItem(key="booking", title="Booking to check")
        return [item], [
            submit_command(
                item,
                command="shipment.task_add",
                args={"shipment_id": str(_shipment(snapshot)), "task": {"title": title}},
                label="Add a task to check the booking",
            )
        ]

    return plan


def command(name: str, args: dict[str, Any] | None = None) -> Plan:
    """One candidate submitting `name` (for refusal tests)."""

    def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
        item = OpenItem(key="act", title="Do something")
        return [item], [
            submit_command(
                item,
                command=name,
                args=args or {"shipment_id": str(_shipment(snapshot))},
                label=f"Run {name}",
            )
        ]

    return plan


def ask_and_wait(until: datetime) -> Plan:
    def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
        ask = OpenItem(key="ask", title="A person must confirm the vessel")
        later = OpenItem(key="later", title="Check back", deadline=until)
        return [ask, later], [
            ask_person(ask, title="Confirm the vessel name", label="Ask a person"),
            wait(later, reason="waiting_on_carrier", label="Wait for the carrier", until=until),
        ]

    return plan


def set_etd(etd: datetime, *, provenance: Provenance = Provenance.AI_TRUSTED_INPUT) -> Plan:
    """Propose `apply_record_change` for the shipment's ETD at the version the snapshot read."""

    def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
        if snapshot.value("shipment.etd") == etd:
            return [], []
        item = OpenItem(key="etd", title="ETD from the booking confirmation", provenance=provenance)
        version = snapshot.version_of("shipment", snapshot.subject_id)
        assert version is not None
        payload = shipment_change_payload(
            shipment_id=snapshot.subject_id,
            expected_version=version,
            change=DetailsUpdated(changes=ShipmentUpdate(etd=etd)),
            evidence=[EvidenceRef(kind="document", id=uuid.uuid4(), page=1, quote="ETD 12 DEC")],
            lines=[ChangeLine(field="etd", before=None, after=etd.isoformat())],
        )
        draft = ProposalDraft(
            action_type=ActionType.APPLY_RECORD_CHANGE,
            summary="Set ETD from the booking confirmation",
            subject_type="shipment",
            subject_id=snapshot.subject_id,
            payload=payload,
            reasoning=Reasoning(
                trigger="The forwarder's booking confirmation was read.",
                reasoning="It gives a sailing date the shipment doesn't have yet.",
                if_approved="The shipment's ETD is set to that date.",
            ),
        )
        return [item], [propose(item, draft=draft, label="Propose the ETD")]

    return plan


class ProbeDesk(Desk):
    key = DeskKey.LOGISTICS
    feature = AIFeature.LIVE_TRACKING
    automation = AutomationKey.LIVE_TRACKING
    subject_type = SubjectType.SHIPMENT
    selector_task = PROBE_TASK
    commands = SHIPMENT_COMMANDS
    opens_on = frozenset({"shipment.created"})
    wakes_on = frozenset({"shipment.updated", "shipment.task_updated", "shipment.track_changed"})

    def __init__(
        self,
        plan: Plan | None = None,
        *,
        commands: frozenset[str] | None = None,
        jobs: frozenset[str] | None = None,
        done: Callable[[Snapshot], bool] | None = None,
        links: Callable[[CaseRef], Sequence[LinkSpec]] | None = None,
    ) -> None:
        self.plan = plan or five_steps
        if commands is not None:
            self.commands = commands
        if jobs is not None:
            self.jobs = jobs
        self._done = done
        self._links = links
        self.snapshots = 0

    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        self.snapshots += 1
        shipment = await scope.repo(ShipmentRepository).get(case.subject_id)
        assert shipment is not None
        tasks = await scope.repo(TaskRepository).for_shipment(case.subject_id)
        mine = [t for t in tasks if t.dedupe_key and t.dedupe_key.startswith(f"desk:{case.id}:")]
        return Snapshot(
            desk=self.key,
            subject_type="shipment",
            subject_id=case.subject_id,
            taken_at=now,
            facts={
                "shipment.status": fact(shipment.status, Provenance.DETERMINISTIC),
                "shipment.etd": fact(shipment.etd, Provenance.PERSON),
                "desk.tasks_added": fact(len(mine), Provenance.DETERMINISTIC),
            },
            versions=(
                RecordVersion(
                    subject_type="shipment", subject_id=case.subject_id, version=shipment.version
                ),
            ),
        )

    async def links(self, scope: DeskScope, case: CaseRef) -> Sequence[LinkSpec]:
        return self._links(case) if self._links else ()

    def open_items(self, snapshot: Snapshot, *, now: datetime) -> list[OpenItem]:
        return self.plan(snapshot, now)[0]

    def candidates(
        self, snapshot: Snapshot, items: Sequence[OpenItem], *, now: datetime
    ) -> list[CandidateType]:
        return self.plan(snapshot, now)[1]

    def done(self, snapshot: Snapshot) -> bool:
        if self._done is not None:
            return self._done(snapshot)
        return snapshot.value("shipment.status") in ("closed", "cancelled")


# ---------------------------------------------------------------- the selector, scripted


def offered(request: LLMRequest) -> list[dict[str, Any]]:
    """The candidates the selector was shown."""
    data = json.loads(request.messages[-1].text)
    candidates: list[dict[str, Any]] = data["candidates"]
    return candidates


def choose(
    text: str, *, note: str = "Plan chosen by the scripted selector."
) -> Callable[[LLMRequest], FakeReply]:
    """A scripted selector reply: every offered candidate whose label contains `text`."""

    def reply(request: LLMRequest) -> FakeReply:
        ids = [c["id"] for c in offered(request) if text in c["does"]]
        return FakeReply(
            output={
                "selected": [{"candidate_id": i, "reason_code": "most_urgent"} for i in ids],
                "note": note,
            }
        )

    return reply


def choose_ids(ids: Iterable[str]) -> dict[str, Any]:
    return {"selected": [{"candidate_id": i, "reason_code": "other"} for i in ids], "note": None}


def probe_config(ceiling: Decimal = Decimal("0.05")) -> RouterConfig:
    return config(
        **{
            PROBE_TASK: task(
                tier=ModelTier.FAST,
                feature=AIFeature.LIVE_TRACKING.value,
                output_schema="desk_selection.v1",
                temperature=None,
                cost_ceiling_usd=ceiling,
            )
        }
    )


def probe_router(
    provider: FakeLLMProvider,
    recorder: AIRunRecorder,
    *,
    features: FeatureGate | None = None,
    cfg: RouterConfig | None = None,
    store: MemoryBudgetStore | None = None,
) -> ModelRouter:
    return ModelRouter(
        cfg or probe_config(),
        {provider.name: provider},
        prompts=PromptRegistry(PROMPTS),
        recorder=recorder,
        budget=BudgetGuard(
            store or MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
        features=features,
    )
