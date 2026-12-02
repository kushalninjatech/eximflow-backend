"""Documents -> checks -> shipment -> approvals glue (M5 demo path, ADR 0041).

`run` builds the check engine's field matrix — the consistency view's (ADR 0125): master data,
booking, every current document (generated ones by what they printed, received ones by their
stored fields), the transport document record, the LC terms and the export declaration — runs
`CheckService.run`, and tells the coordinator how many blocking mismatches are open
(`RiskSignalsUpdated`), so shipment risk follows the paperwork. Without the consistency service
(older wiring) it falls back to the received documents' fields plus POL/POD and HS code.

`propose_correction` drafts the correction request for one discrepancy, deterministically from
the finding (no model), and proposes it through `ApprovalService` (hard rule 2): a person approves
it, the outbox sends it. Recipients are a party and contacts from master data, never message text.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import JsonValue

from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.exceptions import NotFoundError
from app.core.rules_constants import CheckRunTrigger, DiscrepancyStatus, Severity
from app.core.tenancy import TenantContext
from app.repositories.check import DiscrepancyRepository
from app.repositories.document import DocumentRepositories
from app.repositories.shipment import ShipmentRepositories
from app.schemas.approval import ProposalCreate, ProposalOutcome
from app.schemas.check import CheckRunRead, CheckRunRequest
from app.schemas.shipment_requirement import CorrectionRequestCreate
from app.services.approval_service import ApprovalService
from app.services.check_service import CheckService
from app.services.consistency_service import ConsistencyService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import RiskSignalsUpdated

SCALARS = (str, int, bool)


def _value(normalized: Any, text: str | None) -> JsonValue:
    if isinstance(normalized, SCALARS):
        return normalized
    if isinstance(normalized, list) and all(isinstance(v, str) for v in normalized):
        return list(normalized)
    return text


class ShipmentCheckService:
    def __init__(
        self,
        ctx: TenantContext,
        shipments: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
        documents: DocumentRepositories,
        discrepancies: DiscrepancyRepository,
        checks: CheckService,
        approvals: ApprovalService,
        consistency: ConsistencyService | None = None,
    ) -> None:
        self._ctx = ctx
        # The consistency view's matrix (ADR 0125): a check run records what DOC-09 shows.
        self._consistency = consistency
        self._s = shipments
        self._coordinator = coordinator
        self._d = documents
        self._discrepancies = discrepancies
        self._checks = checks
        self._approvals = approvals

    async def matrix(self, shipment_id: uuid.UUID) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """{field_key: {source: {value, document_id}}} and the document sources included."""
        shipment = await self._s.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        fields: dict[str, dict[str, Any]] = {}
        sources: list[str] = []
        seen: dict[str, int] = {}
        for doc in await self._s.requirements.current_documents(shipment.id):
            n = seen[doc.document_type_code] = seen.get(doc.document_type_code, 0) + 1
            source = doc.document_type_code if n == 1 else f"{doc.document_type_code}#{n}"
            sources.append(source)
            for field in await self._d.fields.for_document(doc.id):
                if field.row_index is not None:
                    continue  # table rows are checked line by line by the CheckGraph (later)
                value = _value(field.normalized, field.value_text)
                if value is None:
                    continue
                fields.setdefault(field.field_key, {})[source] = {
                    "value": value,
                    "document_id": str(doc.id),
                }
        master: dict[str, JsonValue] = {}
        if shipment.pol:
            master["transport.pol"] = shipment.pol
        if shipment.pod:
            master["transport.pod"] = shipment.pod
        hs = {ln.hs_code for ln in await self._s.lines.for_shipment(shipment.id) if ln.hs_code}
        if len(hs) == 1:
            master["goods.hs_code"] = hs.pop()
        for key, value in master.items():
            fields.setdefault(key, {})["MASTER"] = {"value": value}
        return fields, sources

    async def run(
        self, shipment_id: uuid.UUID, *, trigger: CheckRunTrigger = CheckRunTrigger.MANUAL
    ) -> CheckRunRead:
        record_only: frozenset[str] = frozenset()
        if self._consistency is not None:
            m = await self._consistency.matrix(shipment_id)
            record_only = m.record_only
            request = CheckRunRequest.model_validate(
                {
                    "shipment_id": shipment_id,
                    "fields": m.fields,
                    "documents": m.documents[:100],
                    "lc_id": m.lc_id,
                    "trigger": trigger,
                }
            )
        else:
            fields, sources = await self.matrix(shipment_id)
            shipment = await self._s.shipments.get_live(shipment_id)
            assert shipment is not None
            request = CheckRunRequest.model_validate(
                {
                    "shipment_id": shipment_id,
                    "fields": fields,
                    "documents": sources,
                    "lc_id": shipment.lc_id,
                    "trigger": trigger,
                }
            )
        result = await self._checks.run(request, record_only=record_only)
        blocking = sum(
            1
            for d in await self._discrepancies.for_shipment(shipment_id)
            if d.status == DiscrepancyStatus.OPEN.value and d.severity == Severity.BLOCKING.value
        )
        await self._coordinator.apply(
            shipment_id, RiskSignalsUpdated(open_blocking_discrepancies=blocking)
        )
        return result

    async def propose_correction(
        self, discrepancy_id: uuid.UUID, data: CorrectionRequestCreate
    ) -> ProposalOutcome:
        discrepancy = await self._discrepancies.get(discrepancy_id)
        if discrepancy is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["discrepancy_not_found"])
        shipment = await self._s.shipments.get_live(discrepancy.shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        document = copy.DOCUMENT_TYPES.get(
            (discrepancy.subject_source or "").split("#", 1)[0], copy.CORRECTIONS["document"]
        )
        fix = discrepancy.suggested_fix or discrepancy.explanation
        subject = copy.CORRECTIONS["subject"].format(document=document, ref=shipment.ref)
        body = copy.CORRECTIONS["body"].format(
            document=document,
            ref=shipment.ref,
            fix=fix,
            note=f"\n\n{data.note.strip()}" if data.note and data.note.strip() else "",
        )
        return await self._approvals.propose(
            ProposalCreate.model_validate(
                {
                    "automation": AutomationKey.DOCUMENT_CHECK,
                    "action_type": ActionType.REQUEST_AMENDMENT,
                    "summary": copy.CORRECTIONS["summary"].format(
                        document=document, ref=shipment.ref
                    )[:300],
                    "subject_type": "discrepancy",
                    "subject_id": discrepancy.id,
                    "channel": data.channel,
                    "recipient_party_id": data.recipient_party_id,
                    "recipient_contact_ids": data.recipient_contact_ids,
                    "payload": {"subject": subject, "body": body, "attachments": []},
                    "reasoning": {
                        "trigger": copy.CORRECTIONS["trigger"].format(rule=discrepancy.rule_name),
                        "reasoning": discrepancy.explanation[:2000],
                        "if_approved": copy.CORRECTIONS["if_approved"],
                    },
                    "dedupe_key": f"correction:{discrepancy.id}:{data.recipient_party_id}",
                }
            )
        )
