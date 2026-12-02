"""Quotations: create, edit drafts, send, revise (new revision, old one superseded), accept (creates
a sales order and its proforma invoice number), reject and expire.

Marking a quotation as sent records that it went to the buyer; delivering it (email, WhatsApp) is a
draft + approval + outbox flow owned by the messaging modules, never done from here (hard rule 2).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource
from app.core.constants import AuditAction, PartyRole, Role
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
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
from app.core.permissions import Permission
from app.core.sales_constants import (
    FX_MAX_AGE_DAYS,
    MarginApprovalStatus,
    MarginDecision,
    ResponseDecision,
    ResponseOutcome,
)
from app.core.tenancy import TenantContext
from app.models.orders import Quotation, QuotationLine
from app.models.sales import QuotationResponse, QuotationResponseLine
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
    QuotationReviseRequest,
    QuotationTransition,
    QuotationUpdate,
)
from app.schemas.pagination import Page
from app.schemas.sales import (
    MarginApprovalRequest,
    QuotationResponseCreate,
    QuotationResponseRead,
    QuotationVersionRead,
    QuotationVersions,
)
from app.services.numbering_service import NumberingService
from app.services.order_states import (
    QUOTATION_EDITABLE,
    QUOTATION_LIVE,
    QUOTATION_TRANSITIONS,
    REVISABLE,
    ensure_transition,
)
from app.services.order_support import (
    BOARD_PER_GROUP,
    DEFAULT_VALIDITY_DAYS,
    Actor,
    DocumentDrafter,
    OrderBase,
    OrderRepositories,
    margin_gate,
    missing_text,
    today,
)
from app.services.payments.matching import FxRate, find_rate
from app.services.pricing import round_money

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
            price_source=PriceSource(
                ln.price_source
                or (PriceSource.MANUAL if ln.unit_price is not None else PriceSource.NONE)
            ).value,
            price_source_ref=ln.price_source_ref,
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


# Margin approval applies while the quotation can still be sent or accepted.
MARGIN_STATUSES = frozenset({QuotationStatus.DRAFT.value, QuotationStatus.SENT.value})


def response_outcome(decisions: builtins.list[ResponseDecision]) -> ResponseOutcome:
    kinds = set(decisions)
    if kinds == {ResponseDecision.ACCEPTED}:
        return ResponseOutcome.ACCEPTED
    if kinds == {ResponseDecision.REJECTED}:
        return ResponseOutcome.REJECTED
    if ResponseDecision.COUNTER in kinds and ResponseDecision.ACCEPTED not in kinds:
        return ResponseOutcome.COUNTERED
    return ResponseOutcome.MIXED


class QuotationService(OrderBase):
    def __init__(
        self,
        ctx: TenantContext,
        repos: OrderRepositories,
        numbering: NumberingService,
        *,
        costs_visible: bool,
        actor: Actor | None = None,
        drafter: DocumentDrafter | None = None,
        policy: AccessPolicy | None = None,
    ) -> None:
        super().__init__(
            ctx, repos, numbering, costs_visible=costs_visible, drafter=drafter, policy=policy
        )
        self._actor = actor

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
        entity_id = data.entity_id
        if data.requirement_id is not None:
            requirement = await self._r.requirements.get_one(data.requirement_id)
            if requirement is None:
                raise NotFoundError(copy.ORDERS["requirement_not_found"])
            self._ensure_live(requirement)
            entity_id = entity_id or requirement.entity_id
        self._ensure_may_write_costs(SensitiveResource.QUOTATION, data.lines)
        await self._products(ln.product_id for ln in data.lines)
        await self._suppliers(ln.supplier_id for ln in data.lines)
        self._check_line_currency(data.currency, data.lines)
        header = data.model_dump(exclude={"lines"})
        await self._payment_term(header, customer_id=data.customer_id, default_from_party=True)
        if header["valid_until"] is None:
            header["valid_until"] = today() + timedelta(days=DEFAULT_VALIDITY_DAYS)
        header["entity_id"] = await self._entity_for(entity_id)
        quotation, _ = await self._insert_quotation(
            Quotation(
                ref=await self._numbering.next("quotation", entity_id=header["entity_id"]),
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
        self._ensure_live(quotation)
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
            self._ensure_may_write_costs(SensitiveResource.QUOTATION, data.lines)
            self._ensure_lines_replaceable(SensitiveResource.QUOTATION, lines)
            await self._products(ln.product_id for ln in data.lines)
            await self._suppliers(ln.supplier_id for ln in data.lines)
            self._check_line_currency(quotation.currency, data.lines)
            new = build_lines(data.lines)
            for ln in new:
                ln.tenant_id = self._ctx.tenant_id
                ln.quotation_id = quotation.id
            lines = await self._r.quotation_lines.replace(quotation.id, new)
        self._reprice(quotation, lines)
        self._reset_stale_approval(quotation)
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
        self._ensure_live(quotation)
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
        await self._ensure_margin_cleared(quotation)
        quotation.status = QuotationStatus.SENT.value
        quotation.sent_at = clock.now()
        await self._expire_timer(quotation)
        await self._advance_requirement(
            quotation.requirement_id, RequirementStatus.QUOTED, why=f"quotation {quotation.ref}"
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
        self._ensure_live(quotation)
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
        self,
        quotation_id: uuid.UUID,
        data: QuotationReviseRequest | None = None,
        *,
        expected_version: int | None,
    ) -> QuotationDetail:
        data = data or QuotationReviseRequest()
        old = await self._require(quotation_id, lock=True)
        self._ensure_live(old)
        if expected_version is not None:
            ensure_version(expected_version, old.version)
        current = QuotationStatus(old.status)
        if current not in REVISABLE:
            raise ConflictError(copy.ORDERS["revise_from"], details={"status": old.status})
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, QuotationStatus.SUPERSEDED)
        revision = max(q.revision for q in await self._r.quotations.revisions(old.ref)) + 1
        lines = [_copy_line(ln) for ln in await self._r.quotation_lines.for_parent(old.id)]
        if data.response_id is not None:
            await self._apply_counter_offer(old, data.response_id, lines)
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
                revision_reason=data.reason,
            ),
            lines,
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
            payload={
                "ref": new.ref,
                "revision": revision,
                "supersedes_id": str(old.id),
                "reason": data.reason,
                "from_response_id": str(data.response_id) if data.response_id else None,
            },
        )
        await self._r.quotations.flush()
        return await self.quotation_detail(new)

    async def accept(
        self, quotation_id: uuid.UUID, data: QuotationAccept, *, expected_version: int | None
    ) -> AcceptResult:
        quotation = await self._require(quotation_id, lock=True)
        self._ensure_live(quotation)
        if expected_version is not None:
            ensure_version(expected_version, quotation.version)
        current = QuotationStatus(quotation.status)
        ensure_transition("quotation", QUOTATION_TRANSITIONS, current, QuotationStatus.ACCEPTED)
        if quotation.valid_until is not None and quotation.valid_until < today():
            raise ConflictError(
                copy.ORDERS["quotation_expired"].format(date=quotation.valid_until.isoformat())
            )
        await self._ensure_margin_cleared(quotation)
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
            # Same path as the issue-proforma action: number, status and the PI document.
            await self._issue_proforma(so, pi_date=None)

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

    # ------------------------------------------------------------ archive (ADR 0089)

    async def archive(self, quotation_id: uuid.UUID, *, expected_version: int | None) -> None:
        """A draft is archived; a sent quotation is rejected, expired or revised instead. When the
        draft was a revision, the revision it superseded comes back as it was."""
        quotation = await self._require(quotation_id, lock=True)
        await self._archive_record(
            quotation,
            subject_type=SUBJECT,
            kind="quotation",
            draft=quotation.status == QuotationStatus.DRAFT.value,
            refused=copy.SALES["not_a_draft"].format(kind="quotation"),
            dependents=await self._sales.queries.quotation_dependents(quotation.id),
            expected_version=expected_version,
        )
        if quotation.supersedes_id is not None:
            await self._reinstate(quotation.supersedes_id, archived=quotation)

    async def restore(self, quotation_id: uuid.UUID) -> QuotationDetail:
        """Bring an archived draft back. A draft revision takes its place again: the revision it
        superseded is superseded again, provided nothing moved on since (409 otherwise)."""
        quotation = await self._require(quotation_id, lock=True)
        previous = None
        if quotation.archived_at is not None and quotation.supersedes_id is not None:
            previous = await self._require(quotation.supersedes_id, lock=True)
            newest = max(
                (
                    q.revision
                    for q in await self._r.quotations.revisions(quotation.ref)
                    if q.archived_at is None
                ),
                default=0,
            )
            if previous.status not in REVISABLE or newest != previous.revision:
                raise ConflictError(
                    copy.SALES["revision_moved_on"],
                    details={"code": "revision_moved_on", "status": previous.status},
                )
        await self._restore_record(quotation, subject_type=SUBJECT, kind="quotation")
        if previous is not None:
            current = QuotationStatus(previous.status)
            previous.status = QuotationStatus.SUPERSEDED.value
            self._touch(previous)
            await self._cancel_timers(SUBJECT, previous.id)
            await self._status_logged(
                previous,
                current,
                QuotationStatus.SUPERSEDED,
                f"revision {quotation.revision} restored",
            )
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        return await self.quotation_detail(quotation)

    async def _reinstate(self, previous_id: uuid.UUID, *, archived: Quotation) -> None:
        """Undo a revision: the superseded quotation returns to rejected (it carries the buyer's
        reason), expired (its validity has passed) or sent."""
        previous = await self._require(previous_id, lock=True)
        if previous.status != QuotationStatus.SUPERSEDED.value or previous.archived_at is not None:
            return
        if previous.decided_at is not None and previous.decision_reason:
            target = QuotationStatus.REJECTED
        elif previous.valid_until is not None and previous.valid_until < today():
            target = QuotationStatus.EXPIRED
        else:
            target = QuotationStatus.SENT
        previous.status = target.value
        self._touch(previous)
        if target is QuotationStatus.SENT:
            await self._expire_timer(previous)
        await self._status_logged(
            previous,
            QuotationStatus.SUPERSEDED,
            target,
            f"revision {archived.revision} archived",
        )

    # ------------------------------------------------------------ versions (QUO-05)

    async def versions(self, quotation_id: uuid.UUID) -> QuotationVersions:
        quotation = await self._require(quotation_id)
        rows = await self._r.quotations.revisions(quotation.ref)
        lines = await self._r.quotation_lines.for_parents([r.id for r in rows])
        visible = self._sees(FieldClass.COST, SensitiveResource.QUOTATION)
        margin_visible = self._sees(FieldClass.MARGIN, SensitiveResource.QUOTATION)
        return QuotationVersions(
            ref=quotation.ref,
            versions=[
                QuotationVersionRead(
                    id=r.id,
                    revision=r.revision,
                    status=r.status,
                    status_label=copy.ORDER_STATUS_LABELS.get(r.status, r.status),
                    revision_reason=r.revision_reason,
                    supersedes_id=r.supersedes_id,
                    valid_until=r.valid_until,
                    sent_at=r.sent_at,
                    decided_at=r.decided_at,
                    decision_reason=r.decision_reason,
                    currency=r.currency,
                    total_amount=r.total_amount,
                    costs_visible=visible,
                    margin_pct=r.margin_pct if margin_visible else None,
                    line_count=len(lines.get(r.id, [])),
                    archived_at=r.archived_at,
                    created_at=r.created_at,
                    created_by=r.created_by,
                    requested=r.id == quotation.id,
                )
                for r in rows
            ],
        )

    # ------------------------------------------------------------ margin approval (QUO-07)

    async def decide_margin(
        self,
        quotation_id: uuid.UUID,
        data: MarginApprovalRequest,
        *,
        expected_version: int | None,
    ) -> QuotationDetail:
        """Request, approve or reject a margin below the workspace floor (ADR 0087)."""
        actor = self._actor
        assert actor is not None, "margin decisions need the caller"
        quotation = await self._require(quotation_id, lock=True)
        self._ensure_live(quotation)
        if expected_version is not None:
            ensure_version(expected_version, quotation.version)
        if quotation.status not in MARGIN_STATUSES:
            raise ConflictError(
                copy.SALES["margin_status"],
                details={"code": "margin_status", "status": quotation.status},
            )
        gate = margin_gate(quotation, await self._margin_floor())
        before = quotation.margin_approval_status
        if data.decision is MarginDecision.REQUEST:
            if Permission.TRADE_WRITE not in actor.permissions:
                raise PermissionDeniedError(copy.SALES["margin_cannot_decide"])
            self._ensure_below_floor(quotation, gate.below_floor)
            if not gate.required:
                raise ConflictError(
                    copy.SALES["margin_already"].format(status="approved"),
                    details={"code": "margin_already"},
                )
            status, pct = MarginApprovalStatus.REQUESTED, None
        else:
            if Permission.APPROVALS_DECIDE not in actor.permissions:
                raise PermissionDeniedError(copy.SALES["margin_cannot_decide"])
            if data.decision is MarginDecision.REJECT:
                if quotation.margin_approval_status != MarginApprovalStatus.REQUESTED.value:
                    raise ConflictError(
                        copy.SALES["margin_not_requested"], details={"code": "margin_not_requested"}
                    )
            else:
                self._ensure_below_floor(quotation, gate.below_floor)
                if not gate.required:
                    raise ConflictError(
                        copy.SALES["margin_already"].format(status="approved"),
                        details={"code": "margin_already"},
                    )
            await self._ensure_may_approve(quotation, actor)
            if data.decision is MarginDecision.APPROVE:
                status, pct = MarginApprovalStatus.APPROVED, quotation.margin_pct
            else:
                status, pct = MarginApprovalStatus.REJECTED, None
        quotation.margin_approval_status = status.value
        quotation.margin_approval_pct = pct
        quotation.margin_approval_note = data.note
        quotation.margin_approval_by = self._ctx.actor_id
        quotation.margin_approval_at = clock.now()
        self._touch(quotation)
        action = {
            MarginApprovalStatus.APPROVED: AuditAction.APPROVE,
            MarginApprovalStatus.REJECTED: AuditAction.REJECT,
        }.get(status, AuditAction.UPDATE)
        label = copy.MARGIN_APPROVAL_LABELS[status.value]
        await self._log(
            action=action,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Margin of quotation {quotation.ref} r{quotation.revision}: {label}",
            event=f"quotation.margin_approval_{status.value}",
            # Events never carry margins (ADR 0025): the approver opens the quotation.
            payload={
                "ref": quotation.ref,
                "revision": quotation.revision,
                "status": status.value,
                "summary": copy.SALES["margin_request_summary"].format(
                    ref=quotation.ref, revision=quotation.revision
                ),
            },
            changes={
                "margin_approval_status": {"from": before, "to": status.value},
                "margin_approval_note": {"from": None, "to": data.note},
            },
        )
        await self._r.quotations.flush()
        await self._r.quotations.refresh(quotation)
        return await self.quotation_detail(quotation)

    @staticmethod
    def _ensure_below_floor(quotation: Quotation, below: bool) -> None:
        if quotation.margin_pct is None:
            raise ConflictError(copy.SALES["margin_unknown"], details={"code": "margin_unknown"})
        if not below:
            raise ConflictError(
                copy.SALES["margin_not_below_floor"], details={"code": "margin_not_below_floor"}
            )

    async def _ensure_may_approve(self, quotation: Quotation, actor: Actor) -> None:
        """Owners always may. Anyone else needs an approval limit (their own, else their role's,
        from the approval-limit settings) at least the quotation's total, and must not be the
        person who prepared it or asked for the approval (ADR 0077, 0087)."""
        if actor.role is Role.OWNER:
            return
        if not self._sees(FieldClass.MARGIN, SensitiveResource.QUOTATION):
            # Nobody signs off a margin they can't see (ADR 0145).
            raise PermissionDeniedError(
                copy.COMPOSE["costs_hidden"], details={"code": "costs_hidden"}
            )
        me = self._ctx.actor_id
        requester = (
            quotation.margin_approval_by
            if quotation.margin_approval_status == MarginApprovalStatus.REQUESTED.value
            else None
        )
        if me is not None and me in {quotation.created_by, requester}:
            raise PermissionDeniedError(copy.SALES["margin_self"], details={"code": "margin_self"})
        limit = await self._approval_limit(actor)
        if limit is None:
            raise PermissionDeniedError(
                copy.SALES["margin_no_limit"], details={"code": "margin_no_limit"}
            )
        amount, currency = limit
        total = quotation.total_amount
        assert total is not None  # a known margin means complete pricing
        if quotation.currency != currency:
            rate = await self._rate(quotation.currency, currency)
            if rate is None:
                raise ConflictError(
                    copy.SALES["margin_needs_rate"].format(base=quotation.currency, quote=currency),
                    details={"code": "fx_rate_missing"},
                )
            total = round_money(total * rate.rate, currency)
        if total > amount:
            raise PermissionDeniedError(
                copy.SALES["margin_over_limit"].format(
                    amount=f"{quotation.currency} {quotation.total_amount:,}",
                    limit=f"{currency} {amount:,}",
                ),
                details={"code": "above_approval_limit"},
            )

    async def _approval_limit(self, actor: Actor) -> tuple[Decimal, str] | None:
        if actor.membership_id is not None:
            member = await self._sales.memberships.get(actor.membership_id)
            if (
                member is not None
                and member.approval_limit_amount is not None
                and member.approval_limit_currency is not None
            ):
                return member.approval_limit_amount, member.approval_limit_currency
        settings = await self._sales.approval_limits.current()
        for row in settings.role_limits if settings is not None else []:
            if str(row.get("role")) == actor.role.value and row.get("amount") is not None:
                return Decimal(str(row["amount"])), str(row["currency"])
        return None

    async def _rate(self, base: str, quote: str) -> FxRate | None:
        on = today()
        rows = await self._sales.fx_rates.around([base, quote], on=on, max_age_days=FX_MAX_AGE_DAYS)
        return find_rate(
            [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows],
            base,
            quote,
            on,
            max_age_days=FX_MAX_AGE_DAYS,
        )

    # ------------------------------------------------------------ buyer responses (QUO-08)

    async def record_response(
        self, quotation_id: uuid.UUID, data: QuotationResponseCreate
    ) -> QuotationResponseRead:
        quotation = await self._require(quotation_id, lock=True)
        self._ensure_live(quotation)
        if quotation.status != QuotationStatus.SENT.value:
            raise ConflictError(
                copy.SALES["response_needs_sent"],
                details={"code": "response_needs_sent", "status": quotation.status},
            )
        lines = {ln.id: ln for ln in await self._r.quotation_lines.for_parent(quotation.id)}
        seen: set[uuid.UUID] = set()
        for answer in data.lines:
            if answer.line_id in seen:
                raise UnprocessableError(
                    copy.SALES["response_lines"], details={"code": "response_lines"}
                )
            seen.add(answer.line_id)
            if answer.line_id not in lines:
                raise UnprocessableError(
                    copy.SALES["response_line_unknown"].format(line=answer.line_id),
                    details={"code": "response_line_unknown"},
                )
        outcome = response_outcome([a.decision for a in data.lines])
        response = await self._sales.responses.add(
            QuotationResponse(
                tenant_id=self._ctx.tenant_id,
                quotation_id=quotation.id,
                outcome=outcome.value,
                channel=data.channel.value if data.channel else None,
                received_at=data.received_at or clock.now(),
                note=data.note,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._sales.response_lines.add_all(
            [
                QuotationResponseLine(
                    tenant_id=self._ctx.tenant_id,
                    response_id=response.id,
                    quotation_line_id=a.line_id,
                    line_no=lines[a.line_id].line_no,
                    decision=a.decision.value,
                    counter_unit_price=a.counter_unit_price,
                    counter_quantity=a.counter_quantity,
                    note=a.note,
                )
                for a in sorted(data.lines, key=lambda a: lines[a.line_id].line_no)
            ]
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=quotation.id,
            summary=f"Recorded the buyer's response to {quotation.ref} r{quotation.revision}: "
            f"{copy.RESPONSE_LABELS[outcome.value].lower()}",
            event="quotation.response_recorded",
            payload={
                "ref": quotation.ref,
                "revision": quotation.revision,
                "response_id": str(response.id),
                "outcome": outcome.value,
                "lines": len(data.lines),
            },
            changes={"responses": {"from": None, "to": outcome.value}},
        )
        found = [r for r in await self._responses(quotation.id) if r.id == response.id]
        return found[0]

    async def _apply_counter_offer(
        self, old: Quotation, response_id: uuid.UUID, lines: builtins.list[QuotationLine]
    ) -> None:
        """Start a revision from the buyer's counter-offer: countered prices and quantities."""
        responses = {r.id: r for r in await self._sales.responses.for_quotation(old.id)}
        if response_id not in responses:
            raise NotFoundError(copy.SALES["response_not_found"])
        answers = (await self._sales.response_lines.for_responses([response_id]))[response_id]
        by_no = {ln.line_no: ln for ln in lines}
        for answer in answers:
            line = by_no.get(answer.line_no)
            if line is None or answer.decision != ResponseDecision.COUNTER.value:
                continue
            if answer.counter_unit_price is not None:
                line.unit_price = answer.counter_unit_price
                line.price_source = PriceSource.MANUAL.value
                line.price_source_ref = copy.SALES["counter_offer_ref"].format(ref=old.ref)[:120]
            if answer.counter_quantity is not None:
                line.quantity = answer.counter_quantity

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
