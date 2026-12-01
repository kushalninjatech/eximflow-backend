"""CheckGraph — cross-document checking for one shipment ("Document check", BUILD_PROMPT §8.6).

collect → check → explain → draft_corrections.

1. **collect**: the shipment's field matrix from master data, the booking, the LC and every current
   document's fields (our generated documents and extracted third-party ones).
2. **check**: `CheckService.run` — the deterministic engine decides every finding and severity.
3. **explain**: for open name/address/description findings only, the `name_equivalence` reader
   says whether the two printed values mean the same and why. Its answer is stored next to the
   finding as "AI analysis"; it never creates, clears or changes the severity of a finding, so a
   model is never the only signal for a blocking one (ADR 0047).
4. **draft_corrections**: open blocking findings on a carrier's document become one correction
   request per document, proposed through `ApprovalService.propose` with recipients from master
   data (the booking's forwarder or carrier and its contacts) — never from document text. An
   approval ends the run (ADR 0002).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, Field

from app.ai.graphs.machine import END, StateMachine, always
from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.document_extraction import NameEquivalence
from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AIRunStatus, Channel
from app.core.rules_constants import CheckRunTrigger, DiscrepancyStatus, Severity
from app.core.tenancy import TenantContext
from app.rules.checks.engine import display, source_label
from app.rules.checks.model import FieldMatrix, SourceKey, source_type
from app.schemas.approval import ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.check import CheckRunRead, CheckRunRequest, DiscrepancyRead

WORKFLOW = "check"

# Fields whose equality is about meaning, not characters: the only ones a model may explain.
FUZZY_FIELDS: dict[str, str] = {
    "consignee.text": "name",
    "notify.text": "name",
    "shipper.name": "name",
    "buyer.name": "name",
    "seller.name": "name",
    "carrier.name": "name",
    "lc.applicant": "name",
    "lc.beneficiary": "name",
    "consignee.address": "address",
    "notify.address": "address",
    "shipper.address": "address",
    "goods.description": "description",
    "lc.goods_description": "description",
}
# Documents a carrier or forwarder issues: their corrections go to the booking's forwarder
# (else the carrier). Our own documents are fixed in EximFlow; other issuers aren't in master
# data yet, so their corrections are left to a person.
CARRIER_DOCUMENTS = frozenset({"BL_DRAFT", "BL", "SWB", "AWB", "BKG", "ARRIVAL_NOTICE", "DO"})
OWN_DOCUMENTS = frozenset({"PI", "CI", "PL", "SI", "VGM", "DGD", "NWPD", "BC", "DRAFT"})
MAX_EXCERPTS = 5


# ---------------------------------------------------------------- what the ports provide


class CollectedShipment(BaseModel):
    shipment_id: uuid.UUID
    shipment_ref: str
    lc_id: uuid.UUID | None = None
    fields: FieldMatrix
    documents: list[SourceKey] = Field(default_factory=list)
    # Source key ("BL_DRAFT", "COA#2") -> the document it came from.
    document_ids: dict[str, uuid.UUID] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CorrectionRecipient:
    party_id: uuid.UUID
    party_name: str
    contact_ids: tuple[uuid.UUID, ...]
    channel: Channel


class DiscrepancyReviewCreate(BaseModel):
    discrepancy_id: uuid.UUID
    check_run_id: uuid.UUID
    fingerprint: str
    kind: str
    equivalent: bool
    confidence: Decimal
    explanation: str
    model: str
    prompt_version: str
    ai_run_id: uuid.UUID
    quotes: list[str]


class CheckPorts(Protocol):
    async def collect(self, shipment_id: uuid.UUID) -> CollectedShipment | None: ...

    async def run_checks(self, request: CheckRunRequest) -> CheckRunRead: ...

    async def has_review(self, discrepancy_id: uuid.UUID, fingerprint: str) -> bool: ...

    async def save_review(self, review: DiscrepancyReviewCreate) -> None: ...

    async def recipient_for(
        self, shipment_id: uuid.UUID, source_type: str
    ) -> CorrectionRecipient | None: ...

    async def propose(self, proposal: ProposalCreate) -> ProposalOutcome: ...


# ---------------------------------------------------------------- state


class ExplainedFinding(BaseModel):
    discrepancy_id: uuid.UUID
    field_key: str
    severity: Severity
    equivalent: bool | None = None
    explanation: str | None = None
    confidence: float | None = None
    skipped: str | None = None  # why no AI analysis (deferred, already reviewed, ...)


class CorrectionDraft(BaseModel):
    source: str
    document_id: uuid.UUID | None
    discrepancy_ids: list[uuid.UUID]
    approval_id: uuid.UUID | None = None
    route: str | None = None
    skipped: str | None = None


class CheckState(BaseModel):
    shipment_id: uuid.UUID
    trigger: CheckRunTrigger = CheckRunTrigger.MANUAL
    # False when the Document check's AI review is turned off (ADR 0080): the deterministic
    # check runs, nothing is explained by a model and no correction is drafted on its own.
    ai_review: bool = True
    found: bool = True
    shipment_ref: str | None = None
    collected: CollectedShipment | None = None
    run: CheckRunRead | None = None
    explained: list[ExplainedFinding] = Field(default_factory=list)
    corrections: list[CorrectionDraft] = Field(default_factory=list)
    ai_run_ids: list[uuid.UUID] = Field(default_factory=list)
    cost_usd: Decimal = Decimal(0)


# ---------------------------------------------------------------- the graph


class CheckGraph:
    def __init__(
        self,
        ctx: TenantContext,
        ports: CheckPorts,
        equivalence: Reader[NameEquivalence],
    ) -> None:
        self._ctx = ctx
        self._ports = ports
        self._equivalence = equivalence
        self.machine: StateMachine[CheckState] = StateMachine(
            name="CheckGraph",
            start="collect",
            nodes={
                "collect": self.collect,
                "check": self.check,
                "explain": self.explain,
                "draft_corrections": self.draft_corrections,
            },
            routes={
                "collect": lambda s: "check" if s.found else END,
                "check": lambda s: "explain" if s.ai_review else END,
                "explain": always("draft_corrections"),
                "draft_corrections": always(END),
            },
        )

    async def run(self, state: CheckState) -> CheckState:
        return await self.machine.run(state)

    async def collect(self, state: CheckState) -> CheckState:
        collected = await self._ports.collect(state.shipment_id)
        if collected is None:
            state.found = False
            return state
        state.collected = collected
        state.shipment_ref = collected.shipment_ref
        return state

    async def check(self, state: CheckState) -> CheckState:
        assert state.collected is not None
        state.run = await self._ports.run_checks(
            CheckRunRequest(
                shipment_id=state.shipment_id,
                fields=state.collected.fields,
                documents=state.collected.documents,
                lc_id=state.collected.lc_id,
                trigger=state.trigger,
            )
        )
        return state

    async def explain(self, state: CheckState) -> CheckState:
        assert state.run is not None
        for d in state.run.discrepancies:
            kind = FUZZY_FIELDS.get(d.field_key)
            if kind is None or d.status is not DiscrepancyStatus.OPEN:
                continue
            values = _values(d)
            if len(values) < 2:
                continue
            item = ExplainedFinding(discrepancy_id=d.id, field_key=d.field_key, severity=d.severity)
            state.explained.append(item)
            if await self._ports.has_review(d.id, d.fingerprint):
                item.skipped = "already_reviewed"
                continue
            result = await self._equivalence.read(
                self._ctx,
                ReaderInput(
                    [UntrustedText(v, f"document:{src}", None) for src, v in values[:2]],
                    context={"kind": kind, "field": d.field_key},
                ),
                workflow=WORKFLOW,
                node="explain",
                shipment_id=state.shipment_id,
            )
            state.ai_run_ids.append(result.run.id)
            state.cost_usd += result.cost_usd
            if not result.ok or result.output is None:
                item.skipped = (
                    "deferred" if result.status is AIRunStatus.DEFERRED else "no_valid_output"
                )
                continue
            out = result.output
            item.equivalent, item.explanation = out.equivalent, out.explanation
            item.confidence = out.confidence
            await self._ports.save_review(
                DiscrepancyReviewCreate(
                    discrepancy_id=d.id,
                    check_run_id=state.run.id,
                    fingerprint=d.fingerprint,
                    kind=kind,
                    equivalent=out.equivalent,
                    confidence=Decimal(str(round(out.confidence, 4))),
                    explanation=out.explanation,
                    model=result.model or "unknown",
                    prompt_version=result.prompt_version,
                    ai_run_id=result.run.id,
                    quotes=[v for _, v in values[:2]],
                )
            )
        return state

    async def draft_corrections(self, state: CheckState) -> CheckState:
        assert state.run is not None
        assert state.collected is not None
        groups: dict[str, list[DiscrepancyRead]] = {}
        for d in state.run.discrepancies:
            if (
                d.severity is Severity.BLOCKING
                and d.status is DiscrepancyStatus.OPEN
                and d.subject_source is not None
            ):
                groups.setdefault(d.subject_source, []).append(d)
        for source, found in sorted(groups.items()):
            draft = CorrectionDraft(
                source=source,
                document_id=state.collected.document_ids.get(source)
                or next(
                    (
                        s.document_id
                        for d in found
                        for s in d.sources
                        if s.source == source and s.document_id
                    ),
                    None,
                ),
                discrepancy_ids=[d.id for d in found],
            )
            state.corrections.append(draft)
            kind = source_type(source)
            if kind in OWN_DOCUMENTS or kind not in CARRIER_DOCUMENTS:
                draft.skipped = "internal_document" if kind in OWN_DOCUMENTS else "no_recipient"
                continue
            recipient = await self._ports.recipient_for(state.shipment_id, kind)
            if recipient is None:
                draft.skipped = "no_recipient"
                continue
            if not recipient.contact_ids:
                draft.skipped = "no_contact"
                continue
            outcome = await self._ports.propose(
                correction_proposal(state, source, draft.document_id, found, recipient)
            )
            draft.approval_id = outcome.approval.id
            draft.route = outcome.route.value
        return state


# ---------------------------------------------------------------- pure helpers


def _values(d: DiscrepancyRead) -> list[tuple[str, str]]:
    out = []
    for s in d.sources:
        if s.value is None or s.role == "lc":
            continue
        out.append((s.source, display(s.value)))
    return out


def correction_body(document: str, shipment: str, findings: Sequence[DiscrepancyRead]) -> str:
    c = copy.CHECK_WORKFLOW
    lines = [
        c["correction_greeting"],
        "",
        c["correction_intro"].format(document=document, shipment=shipment),
        "",
    ]
    for n, d in enumerate(findings, start=1):
        lines.append(f"{n}. {d.suggested_fix or d.explanation}")
    lines += ["", c["correction_closing"].format(document=document)]
    return "\n".join(lines)


def correction_proposal(
    state: CheckState,
    source: str,
    document_id: uuid.UUID | None,
    findings: Sequence[DiscrepancyRead],
    recipient: CorrectionRecipient,
) -> ProposalCreate:
    c = copy.CHECK_WORKFLOW
    document = source_label(source)
    shipment = state.shipment_ref or str(state.shipment_id)
    fingerprints = ",".join(sorted(d.fingerprint for d in findings))
    digest = hashlib.sha256(fingerprints.encode()).hexdigest()[:24]
    excerpts: list[str] = []
    for d in findings:
        for s in d.sources:
            if s.source == source and s.value is not None and len(excerpts) < MAX_EXCERPTS:
                excerpts.append(display(s.value)[:4000])
    return ProposalCreate(
        automation=AutomationKey.DOCUMENT_CHECK,
        action_type=ActionType.REQUEST_AMENDMENT,
        summary=c["correction_summary"].format(document=document, shipment=shipment)[:300],
        subject_type="shipment",
        subject_id=state.shipment_id,
        channel=recipient.channel,
        recipient_party_id=recipient.party_id,
        recipient_contact_ids=list(recipient.contact_ids),
        payload={
            "subject": c["correction_subject"].format(document=document, shipment=shipment)[:300],
            "body": correction_body(document, shipment, findings),
            "attachments": [str(document_id)] if document_id else [],
        },
        reasoning=Reasoning(
            trigger=c["correction_trigger"].format(count=len(findings), document=document),
            reasoning=c["correction_reasoning"].format(document=document, shipment=shipment),
            if_approved=c["correction_if_approved"].format(
                party=recipient.party_name, channel=recipient.channel.value
            ),
        ),
        dedupe_key=f"document_check:{state.shipment_id}:{source}:{digest}",
        inbound_excerpts=excerpts,
    )
