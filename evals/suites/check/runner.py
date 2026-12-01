"""Run the Document check over synthetic shipments and score it against the injected labels.

The field matrix is built by the production builder (`app.services.check_matrix`) from transient
rows: master data from the shipment's truth, and each document's values as extracted (by default
the ground truth exactly as printed, normalised the way extraction stores it). Findings come from
the production engine with the starter check rules; the CheckGraph runs over in-memory ports.

Metrics: recall on blocking injected discrepancies (target 100%) and the false-positive rate
(blocking or warning findings no label explains, over all such findings; target < 5%).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any, cast

from app.ai.extraction.validation import check_value
from app.ai.graphs.check import (
    CheckGraph,
    CheckState,
    CollectedShipment,
    CorrectionRecipient,
    DiscrepancyReviewCreate,
)
from app.ai.readers.base import Reader
from app.ai.schemas.document_extraction import NameEquivalence
from app.core import clock
from app.core.approval_constants import ApprovalRoute, RouteReason
from app.core.constants import ActorType, Channel
from app.core.document_constants import FieldStatus
from app.core.rules_constants import CheckOperator, DiscrepancyStatus, Severity, ShipmentTerm
from app.core.tenancy import TenantContext
from app.models.document import Document, DocumentField
from app.models.product import ProductDGInfo
from app.models.shipment import Booking, Container, Shipment, ShipmentLine
from app.rules.checks.engine import run_checks
from app.rules.checks.model import CheckInput, Finding
from app.rules.lc.terms import LCTerms
from app.rules.starter import starter_check_rules
from app.schemas.approval import ApprovalRead, ProposalCreate, ProposalOutcome
from app.schemas.check import CheckRunRead, CheckRunRequest, DiscrepancyRead
from app.services.check_matrix import MatrixBuilder, add_booking, add_document, add_master
from evals.suites.extraction.runner import registry
from evals.synth.generate import SynthShipment
from evals.synth.master import AS_OF

Label = tuple[str, str]
# Extracted values per document type: (key, row, value as printed). None: use the ground truth.
Extracted = Mapping[str, Sequence[tuple[str, int | None, str]]]


def _at(d: object) -> datetime:
    from datetime import date as _date

    assert isinstance(d, _date)
    return datetime.combine(d, time(12), tzinfo=UTC)


def master_rows(
    s: SynthShipment,
) -> tuple[Shipment, list[ShipmentLine], list[Container], Booking, ProductDGInfo | None]:
    m = s.master
    shipment_id, booking_id = uuid.uuid4(), uuid.uuid4()
    shipment = Shipment(
        id=shipment_id,
        ref=f"EXP-{m.seed:04d}",
        consignee_text=m.consignee.name,
        notify_text=m.notify.name,
        pol=m.pol.locode,
        pod=m.pod.locode,
        incoterm=m.incoterm,
        value_currency=m.currency,
    )
    lines = [
        ShipmentLine(
            line_no=n + 1,
            description=ln.product.description,
            hs_code=ln.product.hs_code,
            packages_count=ln.packages,
            net_weight=ln.net_kg,
            gross_weight=ln.gross_kg,
            weight_unit="KGM",
        )
        for n, ln in enumerate(m.lines)
    ]
    containers = [
        Container(
            container_number=c.number,
            seal_numbers=[c.seal],
            size_type=c.size_type,
            booking_id=booking_id,
        )
        for c in m.containers
    ]
    booking = Booking(
        id=booking_id,
        booking_number=m.booking_number,
        vessel_name=m.vessel,
        voyage_no=m.voyage,
        etd=_at(m.etd),
        eta=_at(m.eta),
    )
    dg = ProductDGInfo(un_number=m.dg[0].removeprefix("UN"), imdg_class=m.dg[1]) if m.dg else None
    return shipment, lines, containers, booking, dg


def _fields(
    doc_id: uuid.UUID, values: Sequence[tuple[str, int | None, str]]
) -> list[DocumentField]:
    out = []
    reg = registry().fields
    for key, row, value in values:
        spec = reg.get(key)
        normalized = check_value(spec, value).normalized if spec else None
        out.append(
            DocumentField(
                id=uuid.uuid4(),
                document_id=doc_id,
                field_key=key,
                row_index=row,
                value_text=value,
                normalized=normalized,
                status=FieldStatus.NEEDS_REVIEW.value,
            )
        )
    return out


def collect(s: SynthShipment, extracted: Extracted | None = None) -> CollectedShipment:
    shipment, lines, containers, booking, dg = master_rows(s)
    b = MatrixBuilder()
    add_master(b, shipment, lines, containers, shipper_name=s.master.shipper.name, dg=dg)
    add_booking(b, booking, containers)
    for kind, f in sorted(s.files.items()):
        doc = Document(id=uuid.uuid4(), document_type_code=kind)
        values = (
            extracted[kind]
            if extracted is not None and kind in extracted
            else [(t.key, t.row, t.value) for t in f.doc.truth()]
        )
        add_document(b, kind, doc, _fields(doc.id, values))
    return CollectedShipment.model_validate(
        {
            "shipment_id": shipment.id,
            "shipment_ref": shipment.ref,
            "fields": b.fields,
            "documents": b.documents,
            "document_ids": b.document_ids,
        }
    )


def lc_terms(s: SynthShipment) -> LCTerms | None:
    m = s.master
    if m.lc is None:
        return None
    return LCTerms(
        lc_number=m.lc.number,
        currency=m.currency,
        amount=m.total_amount.quantize(Decimal("0.01")),
        tolerance_plus_pct=Decimal(m.lc.tolerance_pct),
        tolerance_minus_pct=Decimal(m.lc.tolerance_pct),
        issue_date=m.lc.issue_date,
        expiry_date=m.lc.expiry_date,
        latest_shipment_date=m.lc.latest_shipment,
        port_of_loading=m.pol.locode,
        port_of_discharge=m.pod.locode,
        partial_shipments=ShipmentTerm.NOT_ALLOWED,
        transhipment=ShipmentTerm.ALLOWED,
        goods_description=m.description,
    )


def findings_for(s: SynthShipment, extracted: Extracted | None = None) -> list[Finding]:
    c = collect(s, extracted)
    return run_checks(
        CheckInput(fields=c.fields, documents=c.documents),
        list(starter_check_rules()),
        lc=lc_terms(s),
        as_of=AS_OF,
    )


@dataclass
class CaseResult:
    seed: int
    expected: set[Label]
    found_blocking: set[Label]
    unexplained: list[Finding]
    reported: int

    @property
    def missed(self) -> set[Label]:
        return self.expected - self.found_blocking


@dataclass
class CheckReport:
    cases: list[CaseResult] = field(default_factory=list)

    @property
    def expected(self) -> int:
        return sum(len(c.expected) for c in self.cases)

    @property
    def blocking_recall(self) -> float:
        if not self.expected:
            return 1.0
        return sum(len(c.expected & c.found_blocking) for c in self.cases) / self.expected

    @property
    def false_positive_rate(self) -> float:
        reported = sum(c.reported for c in self.cases)
        return sum(len(c.unexplained) for c in self.cases) / reported if reported else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "cases": len(self.cases),
            "injected_blocking": self.expected,
            "blocking_recall": self.blocking_recall,
            "false_positive_rate": self.false_positive_rate,
            "missed": sorted(m for c in self.cases for m in c.missed),
            "unexplained": [
                f"{f.rule_key}@{f.subject_source}: {f.explanation}"
                for c in self.cases
                for f in c.unexplained
            ],
        }


def score(s: SynthShipment, findings: Sequence[Finding]) -> CaseResult:
    reported = [f for f in findings if f.severity in (Severity.BLOCKING, Severity.WARNING)]
    blocking = {
        (f.rule_key, f.subject_source or "") for f in findings if f.severity is Severity.BLOCKING
    }
    expected = s.expected
    unexplained = [f for f in reported if (f.rule_key, f.subject_source or "") not in expected]
    return CaseResult(s.master.seed, expected, blocking, unexplained, len(reported))


def run_check_eval(
    shipments: Sequence[SynthShipment], extracted: Mapping[int, Extracted] | None = None
) -> CheckReport:
    out = CheckReport()
    for s in shipments:
        out.cases.append(score(s, findings_for(s, (extracted or {}).get(s.master.seed))))
    return out


# ---------------------------------------------------------------- the CheckGraph in memory


def discrepancy_read(
    shipment_id: uuid.UUID,
    run_id: uuid.UUID,
    f: Finding,
    discrepancy_id: uuid.UUID | None = None,
) -> DiscrepancyRead:
    now = clock.now()
    return DiscrepancyRead(
        id=discrepancy_id or uuid.uuid4(),
        shipment_id=shipment_id,
        check_run_id=run_id,
        last_check_run_id=run_id,
        check_rule_id=None,
        rule_key=f.rule_key,
        rule_name=f.rule_name,
        field_key=f.field_key,
        operator=CheckOperator(f.operator),
        severity=f.severity,
        reference=f.reference,
        subject_source=f.subject_source,
        sources=f.sources,
        explanation=f.explanation,
        suggested_fix=f.suggested_fix,
        fingerprint=f.fingerprint,
        status=DiscrepancyStatus.OPEN,
        resolved_by=None,
        resolved_at=None,
        resolution_note=None,
        created_at=now,
        updated_at=now,
    )


class InMemoryCheckPorts:
    def __init__(self, s: SynthShipment, *, forwarder_contact: bool = True) -> None:
        self.shipment = s
        self.collected = collect(s)
        self.forwarder_id = uuid.uuid4()
        self.contact_id = uuid.uuid4() if forwarder_contact else None
        self.reviews: list[DiscrepancyReviewCreate] = []
        self.proposals: list[ProposalCreate] = []
        self.requests: list[CheckRunRequest] = []
        # Like the discrepancies table: one id per fingerprint across re-runs.
        self.ids: dict[str, uuid.UUID] = {}

    async def collect(self, shipment_id: uuid.UUID) -> CollectedShipment | None:
        return self.collected if shipment_id == self.collected.shipment_id else None

    async def run_checks(self, request: CheckRunRequest) -> CheckRunRead:
        self.requests.append(request)
        findings = run_checks(
            CheckInput(fields=request.fields, documents=request.documents),
            list(starter_check_rules()),
            lc=lc_terms(self.shipment),
            as_of=AS_OF,
        )
        run_id = uuid.uuid4()
        now = clock.now()
        return CheckRunRead(
            id=run_id,
            shipment_id=request.shipment_id,
            lc_id=None,
            trigger=request.trigger,
            as_of=AS_OF,
            started_at=now,
            finished_at=now,
            rules_source="starter",
            rules_evaluated=len(starter_check_rules()),
            blocking_count=sum(f.severity is Severity.BLOCKING for f in findings),
            warning_count=sum(f.severity is Severity.WARNING for f in findings),
            info_count=sum(f.severity is Severity.INFO for f in findings),
            discrepancies=[
                discrepancy_read(
                    request.shipment_id,
                    run_id,
                    f,
                    self.ids.setdefault(f.fingerprint, uuid.uuid4()),
                )
                for f in findings
            ],
        )

    async def has_review(self, discrepancy_id: uuid.UUID, fingerprint: str) -> bool:
        return any(
            r.discrepancy_id == discrepancy_id and r.fingerprint == fingerprint
            for r in self.reviews
        )

    async def save_review(self, review: DiscrepancyReviewCreate) -> None:
        self.reviews.append(review)

    async def recipient_for(
        self, shipment_id: uuid.UUID, source_type: str
    ) -> CorrectionRecipient | None:
        contacts = (self.contact_id,) if self.contact_id else ()
        return CorrectionRecipient(
            self.forwarder_id, self.shipment.master.forwarder, contacts, Channel.EMAIL
        )

    async def propose(self, proposal: ProposalCreate) -> ProposalOutcome:
        self.proposals.append(proposal)
        return ProposalOutcome.model_construct(
            route=ApprovalRoute.REQUIRE_APPROVAL,
            route_reason=RouteReason.NO_POLICY,
            approval=cast(Any, ApprovalRead).model_construct(id=uuid.uuid4()),
        )


async def run_check_graph(
    s: SynthShipment, equivalence: Reader[NameEquivalence]
) -> tuple[CheckState, InMemoryCheckPorts]:
    ports = InMemoryCheckPorts(s)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.AI)
    graph = CheckGraph(ctx, ports, equivalence)
    state = await graph.run(CheckState(shipment_id=ports.collected.shipment_id))
    return state, ports
