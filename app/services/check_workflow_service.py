"""Runs the CheckGraph for one shipment ("Document check", BUILD_PROMPT §8.6, ADR 0047).

The deterministic check runs inside one short tenant transaction (`CheckService.run`); the AI
analysis of name/address/description findings runs with no transaction open; each correction
request is proposed through `ApprovalService.propose` in its own short transaction, with the
recipient taken from master data (the booking's forwarder, else its carrier, and that party's
contacts). Re-running is safe: findings reconcile by fingerprint, AI analyses are stored once per
finding, and proposals carry a dedupe key.
"""

from __future__ import annotations

import uuid

from app.ai.graphs.check import (
    CheckGraph,
    CheckState,
    CollectedShipment,
    CorrectionRecipient,
    DiscrepancyReviewCreate,
)
from app.ai.readers.base import Reader
from app.ai.schemas.document_extraction import NameEquivalence
from app.core import copy
from app.core.constants import Channel
from app.core.exceptions import NotFoundError
from app.core.rules_constants import CheckRunTrigger, DiscrepancyStatus, Severity
from app.core.tenancy import TenantContext
from app.models.extraction import DiscrepancyAIReview
from app.models.party import Contact
from app.repositories.extraction import WorkflowRepositories, WorkflowScope
from app.schemas.approval import ProposalCreate, ProposalOutcome
from app.schemas.check import CheckRunRead, CheckRunRequest
from app.schemas.extraction import CheckWorkflowRead, CorrectionDraftRead, DiscrepancyAIReviewRead
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.check_matrix import (
    MatrixBuilder,
    add_booking,
    add_document,
    add_master,
    source_keys,
)
from app.services.check_service import CheckService
from app.services.letter_of_credit_service import LetterOfCreditService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import RiskSignalsUpdated

_SKIP_REASONS = {
    "internal_document": "skip_internal",
    "no_recipient": "skip_no_recipient",
    "no_contact": "skip_no_contact",
}


def pick_contact(contacts: list[Contact]) -> tuple[uuid.UUID, Channel] | None:
    """The primary contact first, then the oldest; email preferred, WhatsApp otherwise."""
    ordered = sorted(contacts, key=lambda c: (not c.is_primary, c.created_at, c.id))
    for c in ordered:
        if c.archived_at is None and c.email:
            return c.id, Channel.EMAIL
    for c in ordered:
        if c.archived_at is None and c.whatsapp:
            return c.id, Channel.WHATSAPP
    return None


class _Ports:
    def __init__(
        self, ctx: TenantContext, scope: WorkflowScope, approvals: ApprovalSettings
    ) -> None:
        self._ctx = ctx
        self._scope = scope
        self._approvals = approvals

    @staticmethod
    def _checks(ctx: TenantContext, r: WorkflowRepositories) -> CheckService:
        lcs = LetterOfCreditService(
            ctx,
            r.lcs,
            r.lc_documents,
            r.lc_conditions,
            r.lc_amendments,
            r.extraction.audit,
            r.extraction.events,
        )
        return CheckService(
            ctx,
            r.check_rules,
            r.check_runs,
            r.discrepancies,
            lcs,
            r.extraction.audit,
            r.extraction.events,
        )

    async def collect(self, shipment_id: uuid.UUID) -> CollectedShipment | None:
        async with self._scope(self._ctx) as r:
            shipment = await r.shipments.shipments.get_live(shipment_id)
            if shipment is None:
                return None
            lines = await r.shipments.lines.for_shipment(shipment.id)
            containers = await r.shipments.containers.for_shipment(shipment.id)
            booking = await r.shipments.bookings.current_for(shipment.id)
            shipper = (
                await r.shipments.parties.get_live(shipment.shipper_id)
                if shipment.shipper_id
                else None
            )
            first_product = lines[0].product_id if lines else None
            dg = await r.product_dg.for_product(first_product) if first_product else None
            docs = await r.extraction.shipment_documents.current_for_shipment(shipment.id)
            types = await r.extraction.runs.latest_types(d.id for d in docs)
            keys = source_keys(docs, types)
            fields = await r.extraction.shipment_documents.fields_for(keys)
            b = MatrixBuilder()
            add_master(
                b,
                shipment,
                lines,
                containers,
                shipper_name=shipper.legal_name if shipper else None,
                dg=dg,
            )
            add_booking(b, booking, containers)
            for doc in docs:
                if doc.id in keys:
                    add_document(b, keys[doc.id], doc, fields[doc.id])
            return CollectedShipment.model_validate(
                {
                    "shipment_id": shipment.id,
                    "shipment_ref": shipment.ref,
                    "lc_id": shipment.lc_id,
                    "fields": b.fields,
                    "documents": b.documents,
                    "document_ids": b.document_ids,
                }
            )

    async def run_checks(self, request: CheckRunRequest) -> CheckRunRead:
        async with self._scope(self._ctx) as r:
            result = await self._checks(self._ctx, r).run(request)
            # Shipment risk follows the paperwork, as on the glue path (ADR 0041): the
            # coordinator records how many blocking mismatches are open, in this transaction.
            blocking = sum(
                1
                for d in await r.discrepancies.for_shipment(request.shipment_id)
                if d.status == DiscrepancyStatus.OPEN.value
                and d.severity == Severity.BLOCKING.value
            )
            await ShipmentCoordinator(self._ctx, r.shipments).apply(
                request.shipment_id, RiskSignalsUpdated(open_blocking_discrepancies=blocking)
            )
            return result

    async def has_review(self, discrepancy_id: uuid.UUID, fingerprint: str) -> bool:
        async with self._scope(self._ctx) as r:
            return await r.extraction.reviews.exists(discrepancy_id, fingerprint)

    async def save_review(self, review: DiscrepancyReviewCreate) -> None:
        async with self._scope(self._ctx) as r:
            if await r.extraction.reviews.exists(review.discrepancy_id, review.fingerprint):
                return
            await r.extraction.reviews.add(
                DiscrepancyAIReview(
                    tenant_id=self._ctx.tenant_id,
                    **review.model_dump(),
                )
            )

    async def recipient_for(
        self, shipment_id: uuid.UUID, source_type: str
    ) -> CorrectionRecipient | None:
        async with self._scope(self._ctx) as r:
            booking = await r.shipments.bookings.current_for(shipment_id)
            party_id = (booking.forwarder_id or booking.carrier_id) if booking else None
            if party_id is None:
                return None
            party = await r.shipments.parties.get_live(party_id)
            if party is None:
                return None
            picked = pick_contact(await r.contacts.for_party(party.id))
            if picked is None:
                return CorrectionRecipient(party.id, party.legal_name, (), Channel.EMAIL)
            contact_id, channel = picked
            return CorrectionRecipient(party.id, party.legal_name, (contact_id,), channel)

    async def propose(self, proposal: ProposalCreate) -> ProposalOutcome:
        async with self._scope(self._ctx) as r:
            service = ApprovalService(self._ctx, r.approvals, settings=self._approvals)
            return await service.propose(proposal)


class CheckWorkflowService:
    def __init__(
        self,
        scope: WorkflowScope,
        equivalence: Reader[NameEquivalence],
        *,
        approvals: ApprovalSettings | None = None,
    ) -> None:
        self._scope = scope
        self._equivalence = equivalence
        self._approvals = approvals or ApprovalSettings()

    async def run(
        self,
        ctx: TenantContext,
        shipment_id: uuid.UUID,
        *,
        trigger: CheckRunTrigger = CheckRunTrigger.MANUAL,
        ai: bool = True,
    ) -> CheckWorkflowRead:
        """`ai=False`: only the deterministic check (the AI review is turned off, ADR 0080)."""
        graph = CheckGraph(ctx, _Ports(ctx, self._scope, self._approvals), self._equivalence)
        state = await graph.run(CheckState(shipment_id=shipment_id, trigger=trigger, ai_review=ai))
        if not state.found or state.run is None:
            raise NotFoundError(
                copy.CHECK_WORKFLOW["shipment_not_found"],
                context={"shipment_id": str(shipment_id)},
            )
        async with self._scope(ctx) as r:
            reviews = await r.extraction.reviews.for_discrepancies(
                d.id for d in state.run.discrepancies
            )
            review_reads = [DiscrepancyAIReviewRead.model_validate(x) for x in reviews]
        return CheckWorkflowRead(
            shipment_id=shipment_id,
            check_run=state.run,
            ai_reviews=review_reads,
            corrections=[
                CorrectionDraftRead(
                    source=c.source,
                    document_id=c.document_id,
                    discrepancy_ids=c.discrepancy_ids,
                    approval_id=c.approval_id,
                    route=c.route,
                    skipped=c.skipped,
                    skipped_reason=copy.CHECK_WORKFLOW[_SKIP_REASONS[c.skipped]]
                    if c.skipped in _SKIP_REASONS
                    else None,
                )
                for c in state.corrections
            ],
            ai_run_ids=state.ai_run_ids,
            cost_usd=state.cost_usd,
        )
