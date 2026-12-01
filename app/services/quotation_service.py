"""Quotations: create, edit drafts, send, revise (new revision, old one superseded), accept (creates
a sales order and its proforma invoice number), reject and expire.

Marking a quotation as sent records that it went to the buyer; delivering it (email, WhatsApp) is a
draft + approval + outbox flow owned by the messaging modules, never done from here (hard rule 2).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import timedelta

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.order_constants import (
    CostSource,
    OrderGroupBy,
    PriceSource,
    PricingStatus,
    QuotationStatus,
    RequirementStatus,
    SalesOrderStatus,
)
from app.models.orders import Quotation, QuotationLine
from app.repositories.company import ApprovalLimitSettingsRepository
from app.repositories.orders import ListFilters
from app.schemas.orders import (
    AcceptResult,
    Board,
    QuotationAccept,
    QuotationCreate,
    QuotationDetail,
    QuotationLineIn,
    QuotationRead,
    QuotationReject,
    QuotationTransition,
    QuotationUpdate,
)
from app.schemas.pagination import Page
from app.services.order_states import (
    QUOTATION_EDITABLE,
    QUOTATION_LIVE,
    QUOTATION_TRANSITIONS,
    REVISABLE,
    SALES_ORDER_TRANSITIONS,
    ensure_transition,
)
from app.services.order_support import (
    BOARD_PER_GROUP,
    DEFAULT_VALIDITY_DAYS,
    OrderBase,
    missing_text,
    today,
)

SUBJECT = "quotation"


def build_lines(data: builtins.list[QuotationLineIn]) -> builtins.list[QuotationLine]:
    return [
        QuotationLine(
            line_no=no,
            product_id=ln.product_id,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            packing=ln.packing,
            unit_price=ln.unit_price,
            discount_pct=ln.discount_pct,
            price_source=(
                PriceSource.MANUAL if ln.unit_price is not None else PriceSource.NONE
            ).value,
            unit_cost=ln.unit_cost,
            cost_source=CostSource.MANUAL.value if ln.unit_cost is not None else None,
            supplier_id=ln.supplier_id,
        )
        for no, ln in enumerate(data, start=1)
    ]


def _copy_line(ln: QuotationLine) -> QuotationLine:
    return QuotationLine(
        line_no=ln.line_no,
        requirement_line_id=ln.requirement_line_id,
        product_id=ln.product_id,
        description=ln.description,
        quantity=ln.quantity,
        unit=ln.unit,
        packing=ln.packing,
        unit_price=ln.unit_price,
        discount_pct=ln.discount_pct,
        price_source=ln.price_source,
        price_source_ref=ln.price_source_ref,
        unit_cost=ln.unit_cost,
        cost_source=ln.cost_source,
        cost_source_ref=ln.cost_source_ref,
        supplier_id=ln.supplier_id,
    )


class QuotationService(OrderBase):
    # ------------------------------------------------------------ reads

    def _filters(
        self,
        statuses: builtins.list[QuotationStatus] | None,
        customer_id: uuid.UUID | None,
        requirement_id: uuid.UUID | None,
        q: str | None,
    ) -> ListFilters:
        # Superseded revisions stay out of lists and sums unless asked for.
        chosen = statuses or [s for s in QuotationStatus if s in QUOTATION_LIVE]
        return ListFilters(
            statuses=tuple(s.value for s in chosen),
            party_id=customer_id,
            requirement_id=requirement_id,
            q=q,
        )

    async def list(
        self,
        *,
        statuses: builtins.list[QuotationStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[QuotationRead]:
        filters = self._filters(statuses, customer_id, requirement_id, q)
        rows, next_cursor = await self._r.quotations.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: OrderGroupBy,
        statuses: builtins.list[QuotationStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
        q: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> Board[QuotationRead]:
        filters = self._filters(statuses, customer_id, requirement_id, q)
        return await self._board(
            stats=await self._r.quotations.group_stats(filters, group_by.value),
            heads=await self._r.quotations.group_heads(filters, group_by.value, per_group),
            group_by=group_by.value,
            statuses=[QuotationStatus(s) for s in filters.statuses or ()],
            show_empty=show_empty,
            per_group=per_group,
            empty_label=copy.ORDERS["no_customer"],
            totals_visible=True,
            to_reads=self._reads,
        )

    async def get(self, quotation_id: uuid.UUID) -> QuotationDetail:
        return await self.quotation_detail(await self._require(quotation_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: QuotationCreate) -> QuotationDetail:
        await self._party(data.customer_id, PartyRole.CUSTOMER)
        if data.requirement_id is not None:
            requirement = await self._r.requirements.get_one(data.requirement_id)
            if requirement is None:
                raise NotFoundError(copy.ORDERS["requirement_not_found"])
        await self._products(ln.product_id for ln in data.lines)
        await self._suppliers(ln.supplier_id for ln in data.lines)
        self._check_line_currency(data.currency, data.lines)
        header = data.model_dump(exclude={"lines"})
        await self._payment_term(header, customer_id=data.customer_id, default_from_party=True)
        if header["valid_until"] is None:
            header["valid_until"] = today() + timedelta(days=DEFAULT_VALIDITY_DAYS)
        quotation, _ = await self._insert_quotation(
            Quotation(
                ref=await self._numbering.next("quotation"),
                revision=1,
                status=QuotationStatus.DRAFT.value,
                **header,
            ),
            build_lines(data.lines),
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Created quotation {quotation.ref}",
            event="quotation.created",
            payload={"ref": quotation.ref, "revision": 1},
        )
        return await self.quotation_detail(quotation)

    async def update(
        self, quotation_id: uuid.UUID, data: QuotationUpdate, *, expected_version: int
    ) -> QuotationDetail:
        quotation = await self._require(quotation_id, lock=True)
        ensure_version(expected_version, quotation.version)
        self._ensure_not_terminal("quotation", quotation.status, QUOTATION_EDITABLE)
        before = QuotationRead.model_validate(quotation).model_dump(mode="json")
        changes = data.model_dump(exclude_unset=True, exclude={"lines"})
        if changes.get("customer_id") is not None:
            await self._party(changes["customer_id"], PartyRole.CUSTOMER)
        await self._payment_term(changes, customer_id=None, default_from_party=False)
        for field, value in changes.items():
            setattr(quotation, field, value)
        lines = await self._r.quotation_lines.for_parent(quotation.id)
        if data.lines is not None:
            await self._products(ln.product_id for ln in data.lines)
            await self._suppliers(ln.supplier_id for ln in data.lines)
            self._check_line_currency(quotation.currency, data.lines)
            new = build_lines(data.lines)
            for ln in new:
                ln.tenant_id = self._ctx.tenant_id
                ln.quotation_id = quotation.id
            lines = await self._r.quotation_lines.replace(quotation.id, new)
        self._reprice(quotation, lines)
        self._touch(quotation)
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        after = QuotationRead.model_validate(quotation).model_dump(mode="json")
        diff = changes_between(before, after)
        if data.lines is not None:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Updated quotation {quotation.ref} r{quotation.revision}",
            event="quotation.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        return await self.quotation_detail(quotation)

    async def transition(
        self, quotation_id: uuid.UUID, data: QuotationTransition, *, expected_version: int | None
    ) -> QuotationDetail:
        match data.to:
            case QuotationStatus.REJECTED:
                if not data.reason:
                    raise ConflictError(copy.ORDERS["reason_required"], details={"to": "rejected"})
                return await self.reject(
                    quotation_id,
                    QuotationReject(reason=data.reason),
                    expected_version=expected_version,
                )
            case QuotationStatus.ACCEPTED:
                raise ConflictError(copy.ORDERS["use_action"].format(action="Accept"))
            case QuotationStatus.SUPERSEDED:
                raise ConflictError(copy.ORDERS["use_action"].format(action="Revise"))
        quotation = await self._require(quotation_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, quotation.version)
        current = QuotationStatus(quotation.status)
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, data.to, reason=data.reason)
        if data.to is QuotationStatus.SENT:
            await self._send(quotation)
        else:  # expired
            quotation.status = data.to.value
            await self._cancel_timers(SUBJECT, quotation.id)
        self._touch(quotation)
        await self._status_logged(quotation, current, data.to, data.reason)
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        return await self.quotation_detail(quotation)

    async def _send(self, quotation: Quotation) -> None:
        if quotation.pricing_status != PricingStatus.COMPLETE.value:
            raise ConflictError(
                copy.ORDERS["pricing_incomplete"].format(
                    missing=missing_text(quotation.pricing_missing)
                ),
                details={"missing": quotation.pricing_missing},
            )
        self._ensure_named_place(quotation.incoterm, quotation.incoterm_place)
        if quotation.valid_until is None:
            raise ConflictError(copy.ORDERS["expiry_needs_date"])
        if quotation.valid_until < today():
            raise ConflictError(copy.ORDERS["validity_past"])
        await self._check_margin_floor(quotation)
        quotation.status = QuotationStatus.SENT.value
        quotation.sent_at = clock.now()
        await self._expire_timer(quotation)
        await self._advance_requirement(
            quotation.requirement_id, RequirementStatus.QUOTED, why=f"quotation {quotation.ref}"
        )

    async def _check_margin_floor(self, quotation: Quotation) -> None:
        """A quotation whose known margin is below the workspace's floor isn't sent (SET-08).
        TODO(C1, QUO-07): route it to an approver instead of refusing."""
        limits = await ApprovalLimitSettingsRepository(self._r.quotations.db).current()
        floor = limits.margin_floor_pct if limits is not None else None
        margin = quotation.margin_pct
        if floor is None or margin is None or margin >= floor:
            return
        raise ConflictError(
            copy.ACCESS["below_margin_floor"].format(
                margin=format(margin.normalize(), "f"), floor=format(floor.normalize(), "f")
            ),
            details={
                "code": "below_margin_floor",
                "margin_pct": format(margin, "f"),
                "floor_pct": format(floor, "f"),
            },
        )

    async def expire(self, quotation_id: uuid.UUID) -> QuotationDetail | None:
        """For the expiry timer: expire a sent quotation whose validity has passed."""
        quotation = await self._require(quotation_id, lock=True)
        if quotation.status != QuotationStatus.SENT.value:
            return None
        if quotation.valid_until is not None and quotation.valid_until >= today():
            return None
        return await self.transition(
            quotation_id, QuotationTransition(to=QuotationStatus.EXPIRED), expected_version=None
        )

    async def reject(
        self, quotation_id: uuid.UUID, data: QuotationReject, *, expected_version: int | None
    ) -> QuotationDetail:
        quotation = await self._require(quotation_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, quotation.version)
        current = QuotationStatus(quotation.status)
        target = QuotationStatus.REJECTED
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, target, reason=data.reason)
        quotation.status = target.value
        quotation.decided_at = clock.now()
        quotation.decision_reason = data.reason
        await self._cancel_timers(SUBJECT, quotation.id)
        self._touch(quotation)
        await self._status_logged(quotation, current, target, data.reason)
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        return await self.quotation_detail(quotation)

    async def revise(
        self, quotation_id: uuid.UUID, *, expected_version: int | None
    ) -> QuotationDetail:
        old = await self._require(quotation_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, old.version)
        current = QuotationStatus(old.status)
        if current not in REVISABLE:
            raise ConflictError(copy.ORDERS["revise_from"], details={"status": old.status})
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, QuotationStatus.SUPERSEDED)
        revision = max(q.revision for q in await self._r.quotations.revisions(old.ref)) + 1
        lines = await self._r.quotation_lines.for_parent(old.id)
        new, _ = await self._insert_quotation(
            Quotation(
                ref=old.ref,
                revision=revision,
                status=QuotationStatus.DRAFT.value,
                supersedes_id=old.id,
                requirement_id=old.requirement_id,
                customer_id=old.customer_id,
                trade_direction=old.trade_direction,
                currency=old.currency,
                incoterm=old.incoterm,
                incoterm_place=old.incoterm_place,
                payment_terms=old.payment_terms,
                payment_term_id=old.payment_term_id,
                payment_term_snapshot=old.payment_term_snapshot,
                notes=old.notes,
                freight_amount=old.freight_amount,
                insurance_amount=old.insurance_amount,
                insurance_rate_pct=old.insurance_rate_pct,
                insurance_cover_pct=old.insurance_cover_pct,
                discount_pct=old.discount_pct,
                discount_amount=old.discount_amount,
                valid_until=today() + timedelta(days=DEFAULT_VALIDITY_DAYS),
            ),
            [_copy_line(ln) for ln in lines],
        )
        old.status = QuotationStatus.SUPERSEDED.value
        self._touch(old)
        await self._cancel_timers(SUBJECT, old.id)
        await self._status_logged(old, current, QuotationStatus.SUPERSEDED, f"revision {revision}")
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=new.id,
            summary=f"Revised quotation {new.ref}: revision {revision}",
            event="quotation.revised",
            payload={"ref": new.ref, "revision": revision, "supersedes_id": str(old.id)},
        )
        await self._r.quotations.flush()
        return await self.quotation_detail(new)

    async def accept(
        self, quotation_id: uuid.UUID, data: QuotationAccept, *, expected_version: int | None
    ) -> AcceptResult:
        quotation = await self._require(quotation_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, quotation.version)
        current = QuotationStatus(quotation.status)
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, QuotationStatus.ACCEPTED)
        if quotation.valid_until is not None and quotation.valid_until < today():
            raise ConflictError(
                copy.ORDERS["quotation_expired"].format(date=quotation.valid_until.isoformat())
            )
        lines = await self._r.quotation_lines.for_parent(quotation.id)
        unmatched = [ln.line_no for ln in lines if ln.product_id is None]
        if unmatched:
            raise ConflictError(copy.ORDERS["lines_need_products"], details={"lines": unmatched})
        await self._party(quotation.customer_id, PartyRole.CUSTOMER)

        so, _ = await self._new_sales_order_from_quotation(
            quotation, lines, status=SalesOrderStatus.DRAFT.value
        )
        so.customer_po_number = data.customer_po_number
        so.customer_po_date = data.customer_po_date
        so.payment_method = data.payment_method
        so.latest_ship_date = data.latest_ship_date
        self._apply_advance(so, pct=data.advance_pct, amount=data.advance_amount)
        await self._log(
            action=AuditAction.CREATE,
            subject_type="sales_order",
            subject_id=so.id,
            summary=f"Created sales order {so.ref} from quotation {quotation.ref}",
            event="sales_order.created",
            payload={"ref": so.ref, "quotation_id": str(quotation.id)},
        )
        if data.issue_pi:
            self._ensure_named_place(so.incoterm, so.incoterm_place)
            ensure_transition(
                "sales order",
                SALES_ORDER_TRANSITIONS,
                SalesOrderStatus.DRAFT,
                SalesOrderStatus.PI_ISSUED,
            )
            so.pi_number = await self._numbering.next("proforma")
            so.pi_date = today()
            so.status = SalesOrderStatus.PI_ISSUED.value
            await self._log(
                action=AuditAction.UPDATE,
                subject_type="sales_order",
                subject_id=so.id,
                summary=f"Issued proforma invoice {so.pi_number}",
                event="sales_order.pi_issued",
                payload={"ref": so.ref, "pi_number": so.pi_number},
            )

        quotation.status = QuotationStatus.ACCEPTED.value
        quotation.decided_at = clock.now()
        self._touch(quotation)
        await self._cancel_timers(SUBJECT, quotation.id)
        await self._status_logged(quotation, current, QuotationStatus.ACCEPTED, None)
        await self._advance_requirement(
            quotation.requirement_id, RequirementStatus.WON, why=f"quotation {quotation.ref}"
        )
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        await self._r.sales_orders.refresh(so)
        names = await self._names([quotation.customer_id])
        return AcceptResult(
            quotation=self.quotation_read(quotation, names),
            sales_order=await self.sales_order_detail(so),
        )

    # ------------------------------------------------------------ helpers

    async def _status_logged(
        self,
        quotation: Quotation,
        current: QuotationStatus,
        target: QuotationStatus,
        reason: str | None,
    ) -> None:
        action = {
            QuotationStatus.ACCEPTED: AuditAction.APPROVE,
            QuotationStatus.REJECTED: AuditAction.REJECT,
        }.get(target, AuditAction.UPDATE)
        await self._log(
            action=action,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Quotation {quotation.ref} r{quotation.revision}: "
            f"{current.value} → {target.value}",
            event=f"quotation.{target.value}",
            payload={
                "ref": quotation.ref,
                "revision": quotation.revision,
                "from": current.value,
                "to": target.value,
                "reason": reason,
            },
            changes={"status": {"from": current.value, "to": target.value}},
        )

    async def _require(self, quotation_id: uuid.UUID, *, lock: bool = False) -> Quotation:
        quotation = await self._r.quotations.get_one(quotation_id, lock=lock)
        if quotation is None:
            raise NotFoundError(
                copy.ORDERS["quotation_not_found"], context={"quotation_id": str(quotation_id)}
            )
        return quotation

    async def _reads(self, rows: builtins.list[Quotation]) -> builtins.list[QuotationRead]:
        names = await self._names(r.customer_id for r in rows)
        return [self.quotation_read(r, names) for r in rows]
