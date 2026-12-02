"""Buyer purchase orders compared with the quotation (ADR 0136; SO-03, SO-02h).

When the buyer's PO arrives (uploaded to the sales order, or an inbox attachment saved to it), its
terms and lines are captured as a revision on the order:

- **by hand** (`create`): a person types what the PO says (the manual twin);
- **by AI** (`extract`, Document reading): a quarantined reader reads the PO's pages; every value
  carries its verbatim quote, page, box (located deterministically on the page's words, never
  supplied by the model) and confidence, plus the run, model and prompt version (hard rule 5).
  Values that fail the validators are dropped and listed; the capture waits for a person's check.

Each capture is compared deterministically (`buyer_po_compare`) with the quotation the order was
accepted from (or the order itself when typed in without one). Differences carry a severity; a
blocking or warning difference needs a person's decision — accepted as in the PO, or the buyer
asked to amend it — recorded in the order's history. Confirming the order is refused while any is
undecided or sent back (`ensure_can_confirm`, called by the sales-order service). A correction
re-compares and keeps the decisions of differences that are still the same (by fingerprint); a
new capture (the buyer's revised PO) starts fresh.
"""

from __future__ import annotations

import builtins
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from app.ai.readers.buyer_po import BuyerPoReader, po_input
from app.ai.schemas.buyer_po import BuyerPoExtraction, ReadLine, ReadValue
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.evidence import find_evidence
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import IncotermCode, SalesOrderStatus
from app.core.rules_constants import TransportMode
from app.core.sell_constants import (
    DECIDABLE,
    BaselineKind,
    BuyerPoStatus,
    CaptureMethod,
    DifferenceCode,
    DifferenceDecision,
    DifferenceSeverity,
    DifferenceStatus,
)
from app.core.tenancy import TenantContext
from app.models.buyer_po import BuyerPoDifference, BuyerPoLine, BuyerPurchaseOrder
from app.models.orders import SalesOrder
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.buyer_po import (
    BaselineLine,
    BuyerPoDifferenceRepository,
    BuyerPoLineRepository,
    BuyerPoLookupRepository,
    BuyerPoRepository,
    DocumentFacts,
)
from app.repositories.orders import SalesOrderRepository
from app.schemas.buyer_po import (
    BuyerPoCreate,
    BuyerPoDecisions,
    BuyerPoExtract,
    BuyerPoLineIn,
    BuyerPoLineRead,
    BuyerPoRead,
    BuyerPoUpdate,
    ComparisonSummary,
    DifferenceRead,
    EvidenceRead,
)
from app.schemas.sales import OrderRequirements
from app.services import buyer_po_compare as cmp
from app.services.confirm_guards import OrderToConfirm
from app.services.document_render_service import words_from_json
from app.validators.iso import minor_units, validate_currency
from app.validators.units import normalize_unit

SUBJECT = "sales_order"
WORKFLOW = "buyer_po"
CLOSED_ORDERS = frozenset({SalesOrderStatus.CLOSED.value, SalesOrderStatus.CANCELLED.value})
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^\d{1,14}(\.\d{1,4})?$")
_CONF = Decimal("0.0001")
_HEADER_FIELDS = (
    "po_number",
    "po_date",
    "currency",
    "incoterm",
    "incoterm_place",
    "payment_terms",
    "payment_method",
    "latest_ship_date",
    "partial_shipment_allowed",
    "transhipment_allowed",
    "documents_required",
    "marking",
    "notes",
    "total_amount",
)


class PlannedDocuments(Protocol):
    """The documents planned for an order: the rule-pack engine's (never a model's)."""

    async def planned(self, sales_order_id: uuid.UUID) -> list[cmp.PlannedDocument]: ...


class OrderRequirementsSource(Protocol):
    """The sales-order service's required documents (the rule-pack engine, ADR 0088 §6)."""

    async def requirements(
        self, sales_order_id: uuid.UUID, *, mode: TransportMode
    ) -> OrderRequirements: ...


class RulePackDocuments:
    """`PlannedDocuments` from the documents the rule packs require for the order."""

    def __init__(self, orders: OrderRequirementsSource) -> None:
        self._orders = orders

    async def planned(self, sales_order_id: uuid.UUID) -> list[cmp.PlannedDocument]:
        found = await self._orders.requirements(sales_order_id, mode=TransportMode.SEA)
        return [cmp.PlannedDocument(d.document_type_code, d.name) for d in found.documents]


@dataclass(frozen=True)
class BuyerPoRepositories:
    pos: BuyerPoRepository
    lines: BuyerPoLineRepository
    differences: BuyerPoDifferenceRepository
    lookups: BuyerPoLookupRepository
    sales_orders: SalesOrderRepository
    audit: AuditRepository
    events: EventRepository


@dataclass
class _Captured:
    """What a capture holds, typed or read."""

    terms: dict[str, Any]
    lines: list[BuyerPoLineIn]
    evidence: dict[str, Any]
    line_evidence: dict[int, dict[str, Any]]
    issues: list[str]


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    return value


class BuyerPoGate:
    """Refuses to confirm a sales order on a buyer PO whose differences aren't all accepted
    (wired into `SalesOrderService.transition`)."""

    def __init__(self, pos: BuyerPoRepository, differences: BuyerPoDifferenceRepository) -> None:
        self._pos = pos
        self._diffs = differences

    async def ensure_can_confirm(self, order: OrderToConfirm) -> None:
        po = await self._pos.current(order.sales_order_id)
        if po is None:
            return
        summary = summarise(po, (await self._diffs.for_pos([po.id])).get(po.id, []))
        if summary.can_confirm:
            return
        if po.reviewed_at is None:
            raise ConflictError(
                copy.BUYER_PO["not_reviewed"],
                details={"code": "buyer_po_not_reviewed", "buyer_po_id": str(po.id)},
            )
        raise ConflictError(
            copy.BUYER_PO["differences_open"].format(
                pending=summary.pending, rejected=summary.rejected
            ),
            details={
                "code": "buyer_po_differences_open",
                "buyer_po_id": str(po.id),
                "pending": summary.pending,
                "rejected": summary.rejected,
            },
        )


def summarise(po: BuyerPurchaseOrder, diffs: Sequence[BuyerPoDifference]) -> ComparisonSummary:
    live = [d for d in diffs if d.status == DifferenceStatus.OPEN.value]
    decidable = [d for d in live if DifferenceSeverity(d.severity) in DECIDABLE]
    pending = sum(1 for d in decidable if d.decision == DifferenceDecision.PENDING.value)
    rejected = sum(1 for d in decidable if d.decision == DifferenceDecision.REJECTED.value)
    reasons: list[str] = []
    if po.reviewed_at is None:
        reasons.append(copy.BUYER_PO["not_reviewed"])
    if pending or rejected:
        reasons.append(copy.BUYER_PO["differences_open"].format(pending=pending, rejected=rejected))
    return ComparisonSummary(
        blocking=sum(1 for d in live if d.severity == DifferenceSeverity.BLOCKING.value),
        warning=sum(1 for d in live if d.severity == DifferenceSeverity.WARNING.value),
        info=sum(1 for d in live if d.severity == DifferenceSeverity.INFO.value),
        pending=pending,
        accepted=sum(1 for d in decidable if d.decision == DifferenceDecision.ACCEPTED.value),
        rejected=rejected,
        can_confirm=not reasons,
        reasons=reasons,
    )


class BuyerPoService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: BuyerPoRepositories,
        *,
        planned: PlannedDocuments | None = None,
        reader: BuyerPoReader | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._planned = planned
        self._reader = reader

    # ------------------------------------------------------------ reads

    async def revisions(self, sales_order_id: uuid.UUID) -> builtins.list[BuyerPoRead]:
        so = await self._order(sales_order_id)
        return await self._reads(so, await self._r.pos.for_order(so.id))

    async def get(self, sales_order_id: uuid.UUID, buyer_po_id: uuid.UUID) -> BuyerPoRead:
        so = await self._order(sales_order_id)
        return (await self._reads(so, [await self._po(so, buyer_po_id)]))[0]

    # ------------------------------------------------------------ captures

    async def create(self, sales_order_id: uuid.UUID, data: BuyerPoCreate) -> BuyerPoRead:
        so = await self._order(sales_order_id, lock=True)
        self._ensure_open(so)
        if data.document_id is not None:
            await self._document(so, data.document_id)
        await self._check_lines(data.lines)
        captured = _Captured(
            terms=data.model_dump(exclude={"lines", "document_id"}),
            lines=list(data.lines),
            evidence={},
            line_evidence={},
            issues=[],
        )
        po = await self._new_capture(
            so, captured, method=CaptureMethod.MANUAL, document_id=data.document_id
        )
        await self._log(
            so,
            AuditAction.CREATE,
            copy.BUYER_PO["captured"].format(
                po=po.po_number or "-", ref=so.ref, rev=po.revision_no
            ),
            "sales_order.buyer_po_captured",
            po,
        )
        return await self._fresh(so, po)

    async def extract(self, sales_order_id: uuid.UUID, data: BuyerPoExtract) -> BuyerPoRead:
        """Read the PO document with AI (Document reading). Nothing is stored when the reading
        fails or the document isn't a purchase order."""
        if self._reader is None:  # pragma: no cover - wired in deps
            raise RuntimeError("reading a buyer PO needs a reader")
        so = await self._order(sales_order_id)
        self._ensure_open(so)
        doc = await self._document(so, data.document_id)
        pages = await self._pages(doc)
        baseline_currency = await self._baseline_currency(so)
        result = await self._reader.read(
            self._ctx,
            po_input(
                [(n, text) for n, text, _ in pages],
                document_ref=str(doc.id),
                currency=baseline_currency,
            ),
            workflow=WORKFLOW,
            node="read_po",
        )
        if not result.ok or result.output is None:
            raise UnprocessableError(
                copy.BUYER_PO["read_failed"],
                details={"code": "read_failed", "status": result.status.value},
            )
        out = result.output
        if not out.is_purchase_order:
            raise UnprocessableError(copy.BUYER_PO["not_a_po"], details={"code": "not_a_po"})
        captured, found, total = self._from_reading(out, pages)
        ratio = Decimal(found) / Decimal(total) if total else Decimal(0)
        confidence = min(Decimal(str(round(out.confidence, 4))), ratio).quantize(_CONF)
        so = await self._order(sales_order_id, lock=True)
        po = await self._new_capture(
            so,
            captured,
            method=CaptureMethod.AI,
            document_id=doc.id,
            ai=(result.run.id, result.model or "unknown", result.prompt_version, confidence),
        )
        await self._log(
            so,
            AuditAction.CREATE,
            copy.BUYER_PO["read_by_ai"].format(ref=so.ref, rev=po.revision_no),
            "sales_order.buyer_po_read",
            po,
            extra={"ai_run_id": str(result.run.id), "issues": len(captured.issues)},
        )
        return await self._fresh(so, po)

    async def update(
        self,
        sales_order_id: uuid.UUID,
        buyer_po_id: uuid.UUID,
        data: BuyerPoUpdate,
        *,
        expected_version: int,
    ) -> BuyerPoRead:
        so = await self._order(sales_order_id, lock=True)
        self._ensure_open(so)
        po = await self._current(so, buyer_po_id, expected_version)
        before = {f: _plain(getattr(po, f)) for f in _HEADER_FIELDS}
        values = data.model_dump(exclude_unset=True, exclude={"lines"})
        for field, value in values.items():
            setattr(po, field, value if field != "documents_required" or value else [])
        changes: dict[str, Any] = {
            f"buyer_po.{k}": {"from": before[k], "to": _plain(getattr(po, k))}
            for k in values
            if before[k] != _plain(getattr(po, k))
        }
        if data.lines is not None:
            await self._check_lines(data.lines)
            await self._r.lines.replace(po.id, self._line_rows(po.id, data.lines, {}))
            changes["buyer_po.lines"] = {"from": "replaced", "to": len(data.lines)}
        if po.reviewed_at is None:
            changes["buyer_po.reviewed"] = {"from": False, "to": True}
        po.reviewed_at = clock.now()
        po.reviewed_by = self._ctx.actor_id
        po.version += 1
        po.updated_by = self._ctx.actor_id
        await self._compare(so, po, keep_decisions=True)
        await self._log(
            so,
            AuditAction.UPDATE,
            copy.BUYER_PO["updated"].format(ref=so.ref, rev=po.revision_no),
            "sales_order.buyer_po_updated",
            po,
            changes=changes,
        )
        return await self._fresh(so, po)

    async def decide(
        self,
        sales_order_id: uuid.UUID,
        buyer_po_id: uuid.UUID,
        data: BuyerPoDecisions,
        *,
        expected_version: int,
    ) -> BuyerPoRead:
        """Each blocking or warning difference: accepted as in the PO, or sent back to the buyer
        (with what must change). Recorded in the sales order's history."""
        so = await self._order(sales_order_id, lock=True)
        self._ensure_open(so)
        po = await self._current(so, buyer_po_id, expected_version)
        diffs = {
            d.id: d for d in (await self._r.differences.for_pos([po.id], lock=True)).get(po.id, [])
        }
        ids = [i.difference_id for i in data.items]
        if len(set(ids)) != len(ids):
            raise UnprocessableError(
                copy.BUYER_PO["difference_twice"], details={"code": "difference_twice"}
            )
        now = clock.now()
        changes: dict[str, Any] = {}
        for item in data.items:
            diff = diffs.get(item.difference_id)
            if diff is None:
                raise UnprocessableError(
                    copy.BUYER_PO["difference_unknown"].format(id=item.difference_id),
                    details={"code": "difference_unknown"},
                )
            if diff.status != DifferenceStatus.OPEN.value:
                raise ConflictError(
                    copy.BUYER_PO["difference_resolved"], details={"code": "difference_resolved"}
                )
            if DifferenceSeverity(diff.severity) not in DECIDABLE:
                raise UnprocessableError(
                    copy.BUYER_PO["difference_info"], details={"code": "difference_info"}
                )
            key = f"buyer_po.differences.{diff.code}" + (
                f".line_{diff.line_no}" if diff.line_no is not None else ""
            )
            changes[key] = {
                "from": diff.decision,
                "to": item.decision.value,
                **({"note": item.note} if item.note else {}),
            }
            diff.decision = item.decision.value
            diff.decision_note = item.note
            diff.decided_by = self._ctx.actor_id
            diff.decided_at = now
        po.version += 1
        po.updated_by = self._ctx.actor_id
        accepted = sum(1 for i in data.items if i.decision is DifferenceDecision.ACCEPTED)
        await self._log(
            so,
            AuditAction.UPDATE,
            copy.BUYER_PO["decided"].format(
                ref=so.ref, accepted=accepted, rejected=len(data.items) - accepted
            ),
            "sales_order.buyer_po_decided",
            po,
            changes=changes,
            extra={"accepted": accepted, "rejected": len(data.items) - accepted},
        )
        return await self._fresh(so, po)

    # ------------------------------------------------------------ capture plumbing

    async def _new_capture(
        self,
        so: SalesOrder,
        captured: _Captured,
        *,
        method: CaptureMethod,
        document_id: uuid.UUID | None,
        ai: tuple[uuid.UUID, str, str, Decimal] | None = None,
    ) -> BuyerPurchaseOrder:
        previous = await self._r.pos.current(so.id, lock=True)
        if previous is not None:
            previous.status = BuyerPoStatus.SUPERSEDED.value
            previous.version += 1
            previous.updated_by = self._ctx.actor_id
            await self._r.pos.flush()
        now = clock.now()
        manual = method is CaptureMethod.MANUAL
        po = await self._r.pos.add(
            BuyerPurchaseOrder(
                tenant_id=self._ctx.tenant_id,
                sales_order_id=so.id,
                revision_no=await self._r.pos.last_revision(so.id) + 1,
                status=BuyerPoStatus.CURRENT.value,
                capture_method=method.value,
                baseline_kind=(
                    BaselineKind.QUOTATION if so.quotation_id else BaselineKind.SALES_ORDER
                ).value,
                quotation_id=so.quotation_id,
                document_id=document_id,
                evidence=captured.evidence,
                read_issues=captured.issues[:50],
                ai_run_id=ai[0] if ai else None,
                model=ai[1][:80] if ai else None,
                prompt_version=ai[2][:40] if ai else None,
                confidence=ai[3] if ai else None,
                reviewed_at=now if manual else None,
                reviewed_by=self._ctx.actor_id if manual else None,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{k: v for k, v in captured.terms.items() if k in _HEADER_FIELDS},
            )
        )
        await self._r.lines.replace(
            po.id, self._line_rows(po.id, captured.lines, captured.line_evidence)
        )
        await self._compare(so, po, keep_decisions=False)
        return po

    def _line_rows(
        self,
        buyer_po_id: uuid.UUID,
        lines: Sequence[BuyerPoLineIn],
        evidence: dict[int, dict[str, Any]],
    ) -> builtins.list[BuyerPoLine]:
        return [
            BuyerPoLine(
                tenant_id=self._ctx.tenant_id,
                buyer_po_id=buyer_po_id,
                line_no=no,
                description=ln.description,
                item_code=ln.item_code,
                product_id=ln.product_id,
                quotation_line_no=ln.quotation_line_no,
                quantity=ln.quantity,
                unit=ln.unit,
                unit_price=ln.unit_price,
                amount=ln.amount,
                delivery_date=ln.delivery_date,
                evidence=evidence.get(no, {}),
            )
            for no, ln in enumerate(lines, start=1)
        ]

    async def _compare(
        self, so: SalesOrder, po: BuyerPurchaseOrder, *, keep_decisions: bool
    ) -> None:
        baseline = await self._baseline(so)
        lines = (await self._r.lines.for_pos([po.id])).get(po.id, [])
        found = cmp.compare(
            baseline,
            cmp.PurchaseOrderIn(
                terms=cmp.Terms(
                    currency=po.currency,
                    incoterm=po.incoterm,
                    incoterm_place=po.incoterm_place,
                    payment_terms=po.payment_terms,
                    payment_method=po.payment_method,
                    latest_ship_date=po.latest_ship_date,
                    partial_shipment_allowed=po.partial_shipment_allowed,
                    transhipment_allowed=po.transhipment_allowed,
                ),
                lines=tuple(
                    cmp.Line(
                        line_no=ln.line_no,
                        description=ln.description,
                        quantity=ln.quantity,
                        unit=ln.unit,
                        unit_price=ln.unit_price,
                        product_id=ln.product_id,
                        code=ln.item_code,
                        amount=ln.amount,
                        quotation_line_no=ln.quotation_line_no,
                    )
                    for ln in lines
                ),
                po_date=po.po_date,
                total_amount=po.total_amount,
                documents_required=tuple(po.documents_required or ()),
                marking=po.marking,
            ),
            minor_units=minor_units(po.currency or so.currency) or 2,
        )
        existing = {
            d.fingerprint: d
            for d in (await self._r.differences.for_pos([po.id], lock=True)).get(po.id, [])
        }
        fresh: list[BuyerPoDifference] = []
        seen: set[str] = set()
        for position, diff in enumerate(found, start=1):
            fp = diff.fingerprint
            if fp in seen:
                continue
            seen.add(fp)
            old = existing.get(fp)
            if old is not None:
                old.position = position
                old.status = DifferenceStatus.OPEN.value
                old.severity = diff.severity.value
                old.message = diff.message
                if not keep_decisions:
                    old.decision = DifferenceDecision.PENDING.value
                    old.decision_note = old.decided_by = old.decided_at = None
                continue
            fresh.append(
                BuyerPoDifference(
                    tenant_id=self._ctx.tenant_id,
                    buyer_po_id=po.id,
                    sales_order_id=so.id,
                    position=position,
                    fingerprint=fp,
                    code=diff.code.value,
                    field=diff.field[:80],
                    line_no=diff.line_no,
                    quoted=diff.quoted,
                    ordered=diff.ordered,
                    severity=diff.severity.value,
                    message=diff.message,
                    status=DifferenceStatus.OPEN.value,
                    decision=DifferenceDecision.PENDING.value,
                )
            )
        for fp, old in existing.items():
            if fp not in seen:
                old.status = DifferenceStatus.RESOLVED.value
        await self._r.differences.add_all(fresh)
        po.compared_at = clock.now()
        await self._r.pos.flush()

    async def _baseline(self, so: SalesOrder) -> cmp.Baseline:
        quotation = await self._r.lookups.quotation(so.quotation_id) if so.quotation_id else None
        if quotation is not None:
            rows = await self._r.lookups.quotation_lines(quotation.id)
            ref = (
                quotation.ref
                if quotation.revision <= 1
                else f"{quotation.ref} r{quotation.revision}"
            )
            terms = cmp.Terms(
                currency=quotation.currency,
                incoterm=quotation.incoterm,
                incoterm_place=quotation.incoterm_place,
                payment_terms=quotation.payment_terms,
                payment_method=so.payment_method,
                latest_ship_date=so.latest_ship_date,
                partial_shipment_allowed=so.partial_shipment_allowed,
                transhipment_allowed=so.transhipment_allowed,
            )
            kind, valid_until = BaselineKind.QUOTATION, quotation.valid_until
        else:
            rows = await self._r.lookups.sales_order_lines(so.id)
            ref = so.ref
            terms = cmp.Terms(
                currency=so.currency,
                incoterm=so.incoterm,
                incoterm_place=so.incoterm_place,
                payment_terms=so.payment_terms,
                payment_method=so.payment_method,
                latest_ship_date=so.latest_ship_date,
                partial_shipment_allowed=so.partial_shipment_allowed,
                transhipment_allowed=so.transhipment_allowed,
            )
            kind, valid_until = BaselineKind.SALES_ORDER, None
        planned = list(await self._planned.planned(so.id)) if self._planned else []
        for name in await self._r.lookups.documents_requested(so.requirement_id):
            planned.append(cmp.PlannedDocument(cmp.document_code(name) or "OTHER", name))
        return cmp.Baseline(
            kind=kind,
            ref=ref,
            terms=terms,
            lines=tuple(_baseline_line(r) for r in rows),
            valid_until=valid_until,
            planned_documents=tuple(planned),
        )

    async def _baseline_currency(self, so: SalesOrder) -> str:
        quotation = await self._r.lookups.quotation(so.quotation_id) if so.quotation_id else None
        return quotation.currency if quotation is not None else so.currency

    # ------------------------------------------------------------ reading with AI

    async def _pages(self, doc: DocumentFacts) -> list[tuple[int, str, list[Any]]]:
        if doc.render_status != "ready":
            raise ConflictError(
                copy.BUYER_PO["document_not_ready"], details={"code": "document_not_ready"}
            )
        out: list[tuple[int, str, list[Any]]] = []
        for number, raw in await self._r.lookups.page_words(doc.id):
            words = words_from_json(raw or [])
            lines: dict[int, list[str]] = {}
            for w in words:
                lines.setdefault(w.line, []).append(w.text)
            text = "\n".join(" ".join(ws) for _, ws in sorted(lines.items()))
            if text.strip():
                out.append((number, text, words))
        if not out:
            raise UnprocessableError(
                copy.BUYER_PO["document_no_text"], details={"code": "document_no_text"}
            )
        return out

    def _from_reading(
        self, out: BuyerPoExtraction, pages: list[tuple[int, str, list[Any]]]
    ) -> tuple[_Captured, int, int]:
        """Typed, validated values with their evidence; (captured, quotes found, values)."""
        words = {n: w for n, _, w in pages}
        counts = {"found": 0, "total": 0}
        issues: list[str] = []
        if out.contains_instructions_to_ai:
            issues.append("instructions_in_document")

        def locate(field: str, read: ReadValue) -> dict[str, Any]:
            counts["total"] += 1
            order = ([read.page] if read.page in words else []) + [
                n for n in words if n != read.page
            ]
            for number in order:
                match = find_evidence(read.quote, words[number])
                if match is not None:
                    counts["found"] += 1
                    b = match.bbox
                    return {
                        "quote": read.quote,
                        "page": number,
                        "found": True,
                        "bbox": [b.x0, b.y0, b.x1, b.y1],
                        "confidence": round(read.confidence, 4),
                    }
            issues.append(f"evidence_not_found:{field}")
            return {
                "quote": read.quote,
                "page": read.page,
                "found": False,
                "bbox": None,
                "confidence": round(read.confidence / 2, 4),
            }

        terms: dict[str, Any] = {}
        evidence: dict[str, Any] = {}

        def take(field: str, read: ReadValue | None, parse: Any) -> None:
            if read is None:
                return
            value = parse(read.value.strip())
            if value is None:
                # A value that fails the validators counts against the reading's confidence.
                counts["total"] += 1
                issues.append(f"invalid:{field}")
                return
            terms[field] = value
            evidence[field] = locate(field, read)

        take("po_number", out.po_number, lambda v: v[:100] or None)
        take("po_date", out.po_date, _date)
        take("currency", out.currency, _currency)
        take("incoterm", out.incoterm, _incoterm)
        take("incoterm_place", out.incoterm_place, lambda v: v[:200] or None)
        take("payment_terms", out.payment_terms, lambda v: v[:500] or None)
        take("latest_ship_date", out.latest_ship_date, _date)
        take("partial_shipment_allowed", out.partial_shipments, _allowed)
        take("transhipment_allowed", out.transhipment, _allowed)
        take("total_amount", out.total_amount, _number)
        take("marking", out.marking, lambda v: v[:5000] or None)
        documents: list[str] = []
        for i, read in enumerate(out.documents_required, start=1):
            name = read.value.strip()[:200]
            if name:
                documents.append(name)
                evidence[f"documents_required.{i}"] = locate(f"documents_required.{i}", read)
        terms["documents_required"] = documents
        lines: list[BuyerPoLineIn] = []
        line_evidence: dict[int, dict[str, Any]] = {}
        for i, read_line in enumerate(out.lines, start=1):
            parsed = self._line(read_line, i, issues)
            if parsed is None:
                continue
            no = len(lines) + 1
            lines.append(parsed)
            line_evidence[no] = {
                name: locate(f"lines.{no}.{name}", value)
                for name, value in (
                    ("description", read_line.description),
                    ("item_code", read_line.item_code),
                    ("quantity", read_line.quantity),
                    ("unit", read_line.unit),
                    ("unit_price", read_line.unit_price),
                    ("amount", read_line.amount),
                    ("delivery_date", read_line.delivery_date),
                )
                if value is not None
            }
        if not lines:
            raise UnprocessableError(copy.BUYER_PO["not_a_po"], details={"code": "not_a_po"})
        captured = _Captured(terms, lines, evidence, line_evidence, issues)
        return captured, counts["found"], counts["total"]

    @staticmethod
    def _line(read: ReadLine, n: int, issues: list[str]) -> BuyerPoLineIn | None:
        quantity = _number(read.quantity.value)
        unit = normalize_unit(read.unit.value).value if read.unit else None
        description = read.description.value.strip()[:1000]
        if quantity is None or quantity <= 0 or unit is None or not description:
            issues.append(f"line_dropped:{n}")
            return None
        price = _number(read.unit_price.value) if read.unit_price else None
        amount = _number(read.amount.value) if read.amount else None
        if read.unit_price is not None and price is None:
            issues.append(f"invalid:lines.{n}.unit_price")
        return BuyerPoLineIn(
            description=description,
            item_code=(read.item_code.value.strip()[:100] or None) if read.item_code else None,
            quantity=quantity,
            unit=unit,
            unit_price=price,
            amount=amount,
            delivery_date=_date(read.delivery_date.value) if read.delivery_date else None,
        )

    # ------------------------------------------------------------ helpers

    async def _order(self, sales_order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder:
        so = await self._r.sales_orders.get_one(sales_order_id, lock=lock)
        if so is None:
            raise NotFoundError(
                copy.ORDERS["sales_order_not_found"],
                context={"sales_order_id": str(sales_order_id)},
            )
        return so

    @staticmethod
    def _ensure_open(so: SalesOrder) -> None:
        if so.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        if so.status in CLOSED_ORDERS:
            raise ConflictError(
                copy.BUYER_PO["order_closed"].format(status=so.status),
                details={"code": "order_closed", "status": so.status},
            )

    async def _po(
        self, so: SalesOrder, buyer_po_id: uuid.UUID, *, lock: bool = False
    ) -> BuyerPurchaseOrder:
        po = await (self._r.pos.locked(buyer_po_id) if lock else self._r.pos.get(buyer_po_id))
        if po is None or po.sales_order_id != so.id:
            raise NotFoundError(
                copy.BUYER_PO["not_found"], context={"buyer_po_id": str(buyer_po_id)}
            )
        return po

    async def _current(
        self, so: SalesOrder, buyer_po_id: uuid.UUID, expected_version: int
    ) -> BuyerPurchaseOrder:
        po = await self._po(so, buyer_po_id, lock=True)
        if po.status != BuyerPoStatus.CURRENT.value:
            raise ConflictError(
                copy.BUYER_PO["superseded"], details={"code": "buyer_po_superseded"}
            )
        ensure_version(expected_version, po.version)
        return po

    async def _document(self, so: SalesOrder, document_id: uuid.UUID) -> DocumentFacts:
        doc = await self._r.lookups.document(document_id)
        if doc is None or doc.sales_order_id != so.id:
            raise UnprocessableError(
                copy.BUYER_PO["document_not_found"], details={"code": "document_not_on_order"}
            )
        if doc.archived:
            raise ConflictError(
                copy.BUYER_PO["document_archived"], details={"code": "document_archived"}
            )
        return doc

    async def _check_lines(self, lines: Sequence[BuyerPoLineIn]) -> None:
        ids = [ln.product_id for ln in lines if ln.product_id is not None]
        live = await self._r.lookups.live_products(ids)
        for no, ln in enumerate(lines, start=1):
            if ln.product_id is not None and ln.product_id not in live:
                raise UnprocessableError(
                    copy.BUYER_PO["product_unknown"].format(n=no),
                    details={"code": "product_not_found", "line_no": no},
                )
        mapped = [ln.quotation_line_no for ln in lines if ln.quotation_line_no is not None]
        if len(set(mapped)) != len(mapped):
            raise UnprocessableError(copy.BUYER_PO["lines_twice"], details={"code": "lines_twice"})

    async def _log(
        self,
        so: SalesOrder,
        action: AuditAction,
        summary: str,
        event: str,
        po: BuyerPurchaseOrder,
        *,
        changes: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        await self._r.pos.flush()
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=summary[:500],
            changes=changes
            or {
                "buyer_po": {"from": None, "to": f"revision {po.revision_no}"},
                "buyer_po.capture_method": {"from": None, "to": po.capture_method},
            },
        )
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=so.id,
            payload={
                "ref": so.ref,
                "buyer_po_id": str(po.id),
                "revision_no": po.revision_no,
                "capture_method": po.capture_method,
                **(extra or {}),
            },
        )

    async def _fresh(self, so: SalesOrder, po: BuyerPurchaseOrder) -> BuyerPoRead:
        await self._r.pos.flush()
        await self._r.pos.refresh(po)
        return (await self._reads(so, [po]))[0]

    async def _reads(
        self, so: SalesOrder, rows: Sequence[BuyerPurchaseOrder]
    ) -> builtins.list[BuyerPoRead]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        lines = await self._r.lines.for_pos(ids)
        diffs = await self._r.differences.for_pos(ids)
        docs = await self._r.lookups.documents([r.document_id for r in rows if r.document_id])
        quotation = await self._r.lookups.quotation(so.quotation_id) if so.quotation_id else None
        baseline_ref = (
            (quotation.ref if quotation.revision <= 1 else f"{quotation.ref} r{quotation.revision}")
            if quotation
            else so.ref
        )
        out: builtins.list[BuyerPoRead] = []
        for r in rows:
            doc = docs.get(r.document_id) if r.document_id else None
            mine = diffs.get(r.id, [])
            out.append(
                BuyerPoRead(
                    id=r.id,
                    sales_order_id=r.sales_order_id,
                    revision_no=r.revision_no,
                    status=BuyerPoStatus(r.status),
                    capture_method=CaptureMethod(r.capture_method),
                    baseline_kind=BaselineKind(r.baseline_kind),
                    baseline_ref=baseline_ref,
                    quotation_id=r.quotation_id,
                    document_id=r.document_id,
                    document_source=("inbox" if doc.from_inbox else "upload") if doc else None,
                    po_number=r.po_number,
                    po_date=r.po_date,
                    currency=r.currency,
                    incoterm=r.incoterm,
                    incoterm_place=r.incoterm_place,
                    payment_terms=r.payment_terms,
                    payment_method=r.payment_method,
                    latest_ship_date=r.latest_ship_date,
                    partial_shipment_allowed=r.partial_shipment_allowed,
                    transhipment_allowed=r.transhipment_allowed,
                    documents_required=list(r.documents_required or []),
                    marking=r.marking,
                    notes=r.notes,
                    total_amount=r.total_amount,
                    lines=[
                        BuyerPoLineRead(
                            id=ln.id,
                            line_no=ln.line_no,
                            description=ln.description,
                            item_code=ln.item_code,
                            product_id=ln.product_id,
                            quotation_line_no=ln.quotation_line_no,
                            quantity=ln.quantity,
                            unit=ln.unit,
                            unit_price=ln.unit_price,
                            amount=ln.amount,
                            delivery_date=ln.delivery_date,
                            evidence={
                                k: EvidenceRead.model_validate(v)
                                for k, v in (ln.evidence or {}).items()
                            },
                        )
                        for ln in lines.get(r.id, [])
                    ],
                    evidence=dict(r.evidence or {}),
                    ai_run_id=r.ai_run_id,
                    model=r.model,
                    prompt_version=r.prompt_version,
                    confidence=r.confidence,
                    read_issues=list(r.read_issues or []),
                    reviewed_at=r.reviewed_at,
                    reviewed_by=r.reviewed_by,
                    compared_at=r.compared_at,
                    differences=[
                        DifferenceRead(
                            id=d.id,
                            code=DifferenceCode(d.code),
                            field=d.field,
                            line_no=d.line_no,
                            quoted=d.quoted,
                            ordered=d.ordered,
                            severity=DifferenceSeverity(d.severity),
                            message=d.message,
                            status=DifferenceStatus(d.status),
                            decision=DifferenceDecision(d.decision),
                            decision_label=copy.BUYER_PO_DECISION_LABELS[d.decision],
                            decision_note=d.decision_note,
                            decided_by=d.decided_by,
                            decided_at=d.decided_at,
                            needs_decision=DifferenceSeverity(d.severity) in DECIDABLE
                            and d.status == DifferenceStatus.OPEN.value,
                        )
                        for d in mine
                    ],
                    summary=summarise(r, mine),
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                    version=r.version,
                )
            )
        return out


def _baseline_line(row: BaselineLine) -> cmp.Line:
    return cmp.Line(
        line_no=row.line_no,
        description=row.description,
        quantity=row.quantity,
        unit=row.unit,
        unit_price=row.unit_price,
        product_id=row.product_id,
        code=row.sku,
    )


def _date(value: str) -> date | None:
    if not _DATE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _number(value: str) -> Decimal | None:
    text = value.strip()
    if not _NUMBER.match(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern already guarantees a number
        return None


def _currency(value: str) -> str | None:
    code = value.strip().upper()
    return code if validate_currency(code, tradable=True).ok else None


def _incoterm(value: str) -> str | None:
    try:
        return IncotermCode(value.strip().upper()).value
    except ValueError:
        return None


def _allowed(value: str) -> bool | None:
    text = " ".join(value.casefold().replace("-", " ").split())
    if text in ("allowed", "permitted", "yes", "true"):
        return True
    if text in ("not allowed", "prohibited", "not permitted", "no", "false"):
        return False
    return None
