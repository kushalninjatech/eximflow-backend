"""Import LCs as applicant (ADR 0397): an LC application drafted from an import purchase order,
submitted to Approvals (it commits the company's credit line), and moved to `applied` only when a
person approves it.

The LC itself is the same record as an export LC (`LetterOfCreditService`); this service adds what
only the applicant side has: the pre-fill from the PO and the supplier, and the submission.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, Protocol

from app.core import clock, copy
from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.provenance import ContentProvenance, Provenance
from app.core.rules_constants import LCRole, LCStatus
from app.models.entity import LegalEntity
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.models.party import Party, PartyAddress
from app.repositories.letter_of_credit import LCTradeRepository
from app.rules.lc import lifecycle
from app.schemas.approval import MoneyIn, ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.auth import CurrentUser
from app.schemas.letter_of_credit import (
    LCApplicationSubmitted,
    LCFromPurchaseOrder,
    LCRead,
    LCTransitionIn,
)
from app.services.approval_service import InternalDecision
from app.services.letter_of_credit_service import LetterOfCreditService, transition_conflict

SUBJECT = "letter_of_credit"


class Proposer(Protocol):
    """`ApprovalService.propose` (hard rule 2: the commitment goes through Approvals)."""

    async def propose(self, data: ProposalCreate) -> ProposalOutcome: ...


class ImportLCService:
    def __init__(
        self,
        lcs: LetterOfCreditService,
        trade: LCTradeRepository,
        approvals: Proposer | None = None,
    ) -> None:
        self._lcs = lcs
        self._trade = trade
        self._approvals = approvals

    # ------------------------------------------------------------ LC-02 "Import LC" mode

    async def create_from_po(
        self, purchase_order_id: uuid.UUID, data: LCFromPurchaseOrder
    ) -> LCRead:
        """An application for the PO: the requested expiry from the body; amount, currency,
        beneficiary, applicant, goods, ports and latest shipment date from the PO and supplier."""
        po = await self._trade.purchase_order(purchase_order_id)
        if po is None:
            raise NotFoundError(
                copy.LETTERS_OF_CREDIT["purchase_order_not_found"],
                context={"purchase_order_id": str(purchase_order_id)},
            )
        # Import, not cancelled, a supplier: refused before anything is computed.
        _, supplier_id = await self._lcs.check_applicant_links(po.id, po.supplier_id)
        if po.total_amount is None or po.total_amount <= 0:
            raise UnprocessableError(
                copy.LETTERS_OF_CREDIT["purchase_order_not_priced"].format(ref=po.ref),
                details={"code": "purchase_order_not_priced"},
            )
        if data.expiry_date < clock.now().date():
            raise UnprocessableError(
                copy.LETTERS_OF_CREDIT["expiry_past"],
                details={"code": "lc_dates", "field": "expiry_date"},
            )
        supplier = await self._trade.party(supplier_id) if supplier_id else None
        address = await self._trade.party_address(supplier_id) if supplier_id else None
        entity = await self._trade.legal_entity(po.entity_id)
        lines = await self._trade.purchase_order_lines(po.id)
        fields: dict[str, Any] = {
            "currency": po.currency,
            "amount": po.total_amount,
            "expiry_date": data.expiry_date,
            "expiry_place": data.expiry_place,
            "latest_shipment_date": data.latest_shipment_date or po.cargo_ready_date,
            "beneficiary": beneficiary_text(supplier, address),
            "applicant": applicant_text(entity),
            "goods_description": goods_text(po, lines),
            "port_of_loading": po.port_of_loading,
            "port_of_discharge": po.port_of_discharge,
        }
        lc = await self._lcs.create_application(
            {k: v for k, v in fields.items() if v is not None},
            purchase_order_id=po.id,
            beneficiary_party_id=supplier_id,
        )
        return await self._lcs.read_of(lc)

    # ------------------------------------------------------------ submit (application → applied)

    async def submit_application(
        self, lc_id: uuid.UUID, data: LCTransitionIn, *, expected_version: int
    ) -> LCApplicationSubmitted:
        """`{to: "applied"}`: proposes `submit_lc_application` (never automatic) and leaves the LC
        in `application_draft` until a person approves it. Resubmitting the same version returns
        the same approval."""
        if self._approvals is None:  # pragma: no cover - wired in deps
            raise RuntimeError("ImportLCService needs an ApprovalService to submit applications")
        lc = await self._lcs.require(lc_id, lock=True)
        current = LCStatus(lc.status)
        # Status before version: an old ETag still gets the meaningful 409.
        try:
            lifecycle.check_transition(
                current,
                LCStatus.APPLIED,
                reason=data.reason,
                expiry_date=lc.expiry_date,
                today=clock.now().date(),
                drawings=lifecycle.LCDrawingCounts(),
                role=LCRole(lc.role),
                lc_number=lc.lc_number,
                issue_date=lc.issue_date,
            )
        except lifecycle.LCTransitionError as exc:
            raise transition_conflict(exc.code, current, LCStatus.APPLIED) from exc
        ensure_version(expected_version, lc.version)
        beneficiary = (lc.beneficiary or "").split("\n", 1)[0] or "-"
        amount = format(lc.amount, "f")
        base_key = f"lc_application:{lc.id}:{lc.version}"
        proposal = ProposalCreate(
            automation=AutomationKey.COLLECTIONS,
            action_type=ActionType.SUBMIT_LC_APPLICATION,
            # Named as the LC's audit lines name it (its number, else its purchase order).
            summary=copy.LC_LIFECYCLE["application_submitted"].format(
                ref=await self._lcs.application_ref(lc)
            )[:300],
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_id": str(lc.id),
                "version": lc.version,
                "currency": lc.currency,
                "amount": amount,
                "purchase_order_id": str(lc.purchase_order_id) if lc.purchase_order_id else None,
            },
            reasoning=Reasoning(
                trigger=data.reason or copy.ACTION_LABELS["submit_lc_application"],
                reasoning=copy.LETTERS_OF_CREDIT["application_reasoning"].format(
                    currency=lc.currency, amount=amount, beneficiary=beneficiary
                )[:2000],
                if_approved=copy.LETTERS_OF_CREDIT["application_if_approved"],
            ),
            money=MoneyIn(amount=lc.amount, currency=lc.currency),
            dedupe_key=base_key,
            trigger_provenance=Provenance.PERSON,
            content_provenance=ContentProvenance.TEMPLATE,
        )
        outcome = await self._approvals.propose(proposal)
        # The same version again returns its pending approval; one that was rejected or expired
        # is followed by a new one (keyed after it), so a person can always submit again.
        while outcome.approval.status is not ApprovalStatus.PENDING:
            key = f"{base_key}:after:{outcome.approval.id}"
            outcome = await self._approvals.propose(proposal.model_copy(update={"dedupe_key": key}))
        await self._lcs.record_submission(lc, outcome.approval.id)
        return LCApplicationSubmitted(
            approval_id=outcome.approval.id, status=LCStatus.APPLICATION_DRAFT
        )


class LCApplicationApplier:
    """`ApprovalApplier` for `submit_lc_application`: approved → the LC moves to `applied` at the
    version the approver saw; rejected → it stays an application draft."""

    def __init__(self, lcs: LetterOfCreditService) -> None:
        self._lcs = lcs

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        if not decision.approved:
            return
        lc_id, version = _target(decision)
        await self._lcs.apply_submission(lc_id, version=version, approval_id=decision.approval_id)


def _target(decision: InternalDecision) -> tuple[uuid.UUID, int]:
    try:
        lc_id = uuid.UUID(str(decision.payload["lc_id"]))
        version = int(decision.payload["version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ConflictError(
            copy.LC_LIFECYCLE["application_changed"], details={"code": "application_changed"}
        ) from exc
    if decision.subject_id is not None and decision.subject_id != lc_id:
        raise ConflictError(
            copy.LC_LIFECYCLE["application_changed"], details={"code": "application_changed"}
        )
    return lc_id, version


# ------------------------------------------------------------ pre-fill (pure formatting)


def beneficiary_text(party: Party | None, address: PartyAddress | None) -> str | None:
    """Field 59: the supplier's legal name and address from master data."""
    if party is None:
        return None
    lines = [party.legal_name]
    if address is not None:
        lines += [
            address.line1,
            *([address.line2] if address.line2 else []),
            ", ".join(
                p for p in (address.city, address.region, address.postal_code, address.country) if p
            ),
        ]
    else:
        lines.append(party.country)
    return "\n".join(lines)


def applicant_text(entity: LegalEntity | None) -> str | None:
    """Field 50: our legal entity that placed the order."""
    if entity is None:
        return None
    lines = [entity.legal_name]
    address = entity.registered_address or {}
    for key in ("line1", "line2"):
        value = address.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(value.strip())
    place = [
        str(address[k])
        for k in ("city", "region", "postal_code")
        if isinstance(address.get(k), str) and str(address[k]).strip()
    ]
    lines.append(", ".join([*place, entity.country]))
    return "\n".join(lines)


def goods_text(po: PurchaseOrder, lines: list[PurchaseOrderLine]) -> str | None:
    """Field 45A: one line per PO line (description, quantity and unit), then the Incoterm."""
    out = [f"{line.description}, {_qty(line.quantity)} {line.unit}" for line in lines]
    if po.incoterm:
        out.append(
            f"{po.incoterm} {po.incoterm_place} (Incoterms 2020)"
            if po.incoterm_place
            else f"{po.incoterm} (Incoterms 2020)"
        )
    out.append(f"As per purchase order {po.ref}")
    return "\n".join(out) if out else None


def _qty(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
