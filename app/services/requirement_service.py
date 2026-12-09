"""Requirements (RFQs): create, update, move through their statuses, and draft a quotation.

A drafted quotation copies the requirement, takes the last price this customer saw for each
product (from earlier quotations and orders in the same currency, same Incoterm first), and the
latest supplier cost from purchase orders. AI extraction of requirements comes later; this module
stores its per-field confidence and evidence.
"""

from __future__ import annotations

import builtins
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction, PartyRole, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import (
    CostSource,
    IncotermCode,
    OrderGroupBy,
    PriceSource,
    QuotationStatus,
    RequirementStatus,
)
from app.models.orders import Quotation, QuotationLine, Requirement, RequirementLine
from app.repositories.orders import ListFilters, PriceHit
from app.repositories.records import MemberDirectory  # --- #653 enquiry owner
from app.schemas.orders import (
    Board,
    QuotationDetail,
    QuotationDraftRequest,
    QuotationRevision,
    RequirementCreate,
    RequirementDetail,
    RequirementLineIn,
    RequirementLineRead,
    RequirementRead,
    RequirementTransition,
    RequirementUpdate,
)
from app.schemas.pagination import Page
from app.services.order_states import (
    REQUIREMENT_EDITABLE,
    REQUIREMENT_TRANSITIONS,
    ensure_transition,
)
from app.services.order_support import (
    BOARD_PER_GROUP,
    DEFAULT_VALIDITY_DAYS,
    OrderBase,
)

SUBJECT = "requirement"
# Enquiries that haven't reached a quotation: archived rather than cancelled (ADR 0089).
ARCHIVABLE = frozenset({RequirementStatus.NEW.value, RequirementStatus.ANALYSING.value})


def _lines(
    requirement_id: uuid.UUID, tenant_id: uuid.UUID, data: list[RequirementLineIn]
) -> list[RequirementLine]:
    return [
        RequirementLine(
            tenant_id=tenant_id,
            requirement_id=requirement_id,
            line_no=no,
            description=ln.description,
            product_id=ln.product_id,
            grade=ln.grade,
            specs=ln.specs,
            quantity=ln.quantity,
            unit=ln.unit,
            packing=ln.packing,
            target_price=ln.target_price,
            analysis=_analysis(ln.analysis),
        )
        for no, ln in enumerate(data, start=1)
    ]


def _analysis(value: Any) -> dict[str, Any]:
    return {str(k): v.model_dump(mode="json") for k, v in (value or {}).items()}


def _best_price(hits: list[PriceHit], incoterm: str) -> dict[uuid.UUID, PriceHit]:
    """Per product: same Incoterm first, then the most recent."""
    best: dict[uuid.UUID, PriceHit] = {}
    for hit in sorted(hits, key=lambda h: (h.incoterm == incoterm, h.at), reverse=True):
        best.setdefault(hit.product_id, hit)
    return best


def _price_ref(hit: PriceHit) -> str:
    ref = f"{hit.ref} r{hit.revision}" if hit.revision else hit.ref
    return f"{ref} · {hit.incoterm or '-'} · {hit.at.date().isoformat()}"[:120]


class RequirementService(OrderBase):
    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        statuses: builtins.list[RequirementStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        owner: str | None = None,
    ) -> Page[RequirementRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=customer_id,
            q=q,
            owner=self._owner_filter(owner),
        )
        rows, next_cursor = await self._r.requirements.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: OrderGroupBy,
        statuses: builtins.list[RequirementStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        q: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
        owner: str | None = None,
    ) -> Board[RequirementRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=customer_id,
            q=q,
            owner=self._owner_filter(owner),
        )
        return await self._board(
            stats=await self._r.requirements.group_stats(filters, group_by.value),
            heads=await self._r.requirements.group_heads(filters, group_by.value, per_group),
            group_by=group_by.value,
            statuses=statuses or list(RequirementStatus),
            show_empty=show_empty,
            per_group=per_group,
            empty_label=copy.ORDERS["no_customer"],
            totals_visible=False,
            to_reads=self._reads,
        )

    async def get(self, requirement_id: uuid.UUID) -> RequirementDetail:
        return await self._detail(await self._require(requirement_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: RequirementCreate) -> RequirementDetail:
        if data.customer_id is not None:
            await self._party(data.customer_id, PartyRole.CUSTOMER)
        await self._products(ln.product_id for ln in data.lines)
        values = data.model_dump(
            exclude={"lines", "analysis", "received_at", "entity_id", "owner_user_id"}
        )
        entity_id = await self._entity_for(data.entity_id)
        owner_id = await self._owner_on_create(data)
        requirement = await self._r.requirements.add(
            Requirement(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                entity_id=entity_id,
                ref=await self._numbering.next("rfq", entity_id=entity_id),
                status=RequirementStatus.NEW.value,
                received_at=data.received_at or clock.now(),
                analysis=_analysis(data.analysis),
                owner_user_id=owner_id,
                **values,
            )
        )
        await self._r.requirement_lines.replace(
            requirement.id, _lines(requirement.id, self._ctx.tenant_id, data.lines)
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=requirement.id,
            summary=f"Recorded requirement {requirement.ref}",
            event="requirement.created",
            payload={"ref": requirement.ref, "source_channel": requirement.source_channel},
        )
        # A person gave it to someone else: that member is told. System-created enquiries
        # (leads) emit nothing here: `lead_received` already tells the owner.
        if (
            owner_id is not None
            and self._ctx.actor_type == ActorType.HUMAN
            and owner_id != self._ctx.actor_id
        ):
            await self._owner_changed(requirement, None, owner_id)
        return await self._detail(requirement)

    async def update(
        self, requirement_id: uuid.UUID, data: RequirementUpdate, *, expected_version: int
    ) -> RequirementDetail:
        requirement = await self._require(requirement_id, lock=True)
        self._ensure_live(requirement)
        ensure_version(expected_version, requirement.version)
        changes = data.model_dump(exclude_unset=True, exclude={"lines", "analysis"})
        # --- #653 enquiry owner: reassigning is allowed on a closed enquiry (not an archived one);
        # every other field keeps the editable-status rule.
        owner_only = set(data.model_fields_set) == {"owner_user_id"}
        if not owner_only:
            self._ensure_not_terminal("requirement", requirement.status, REQUIREMENT_EDITABLE)
        before = RequirementRead.model_validate(requirement).model_dump(mode="json")
        previous_owner = requirement.owner_user_id
        if "owner_user_id" in changes:
            await self._check_owner(changes["owner_user_id"])
        if changes.get("customer_id") is not None:
            await self._party(changes["customer_id"], PartyRole.CUSTOMER)
        start = changes.get("delivery_from", requirement.delivery_from)
        end = changes.get("delivery_to", requirement.delivery_to)
        if start and end and start > end:
            raise ConflictError(copy.ORDERS["delivery_window"])
        for field, value in changes.items():
            setattr(requirement, field, value)
        if "analysis" in data.model_fields_set:
            requirement.analysis = _analysis(data.analysis)
        fields = set(changes) | ({"analysis"} & data.model_fields_set)
        if data.lines is not None:
            await self._products(ln.product_id for ln in data.lines)
            await self._r.requirement_lines.replace(
                requirement.id, _lines(requirement.id, self._ctx.tenant_id, data.lines)
            )
            fields.add("lines")
        self._touch(requirement)
        await self._r.requirements.flush()
        await self._r.requirements.refresh(requirement)
        after = RequirementRead.model_validate(requirement).model_dump(mode="json")
        diff = changes_between(before, after, fields=fields - {"lines"})
        if "lines" in fields:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=requirement.id,
            summary=f"Updated requirement {requirement.ref}",
            event="requirement.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        if requirement.owner_user_id != previous_owner:
            await self._owner_changed(requirement, previous_owner, requirement.owner_user_id)
        return await self._detail(requirement)

    async def transition(
        self,
        requirement_id: uuid.UUID,
        data: RequirementTransition,
        *,
        expected_version: int | None,
    ) -> RequirementDetail:
        requirement = await self._require(requirement_id, lock=True)
        self._ensure_live(requirement)
        if expected_version is not None:
            ensure_version(expected_version, requirement.version)
        await self._move(requirement, data.to, reason=data.reason)
        await self._r.requirements.flush()
        await self._r.requirements.refresh(requirement)
        return await self._detail(requirement)

    async def _move(
        self, requirement: Requirement, target: RequirementStatus, *, reason: str | None
    ) -> None:
        current = RequirementStatus(requirement.status)
        ensure_transition("requirement", REQUIREMENT_TRANSITIONS, current, target, reason=reason)
        requirement.status = target.value
        self._touch(requirement)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=requirement.id,
            summary=f"Requirement {requirement.ref}: {current.value} → {target.value}",
            event="requirement.status_changed",
            payload={"from": current.value, "to": target.value, "reason": reason},
            changes={"status": {"from": current.value, "to": target.value}},
        )

    # ------------------------------------------------------------ quotation draft

    async def draft_quotation(
        self, requirement_id: uuid.UUID, data: QuotationDraftRequest
    ) -> QuotationDetail:
        requirement = await self._require(requirement_id, lock=True)
        self._ensure_live(requirement)
        self._ensure_not_terminal("requirement", requirement.status, REQUIREMENT_EDITABLE)
        if requirement.customer_id is None:
            raise ConflictError(copy.ORDERS["needs_customer"])
        customer = await self._party(requirement.customer_id, PartyRole.CUSTOMER)
        lines = await self._r.requirement_lines.for_parent(requirement.id)
        if not lines:
            raise ConflictError(copy.ORDERS["needs_lines"])
        no_qty = [str(ln.line_no) for ln in lines if ln.quantity is None or ln.unit is None]
        if no_qty:
            raise ConflictError(
                copy.ORDERS["quantity_missing"].format(lines=", ".join(no_qty)),
                details={"lines": [int(n) for n in no_qty]},
            )

        currency = (
            data.currency
            or requirement.currency
            or customer.default_currency
            or await self._base_currency()
        )
        incoterm = data.incoterm or (
            IncotermCode(requirement.incoterm) if requirement.incoterm else IncotermCode.FOB
        )
        product_ids = [ln.product_id for ln in lines if ln.product_id is not None]
        hits = await self._r.quotations.customer_prices(
            requirement.customer_id, product_ids, currency
        )
        hits += await self._r.sales_orders.customer_prices(
            requirement.customer_id, product_ids, currency
        )
        prices = _best_price(hits, incoterm.value)
        costs = await self._r.purchase_orders.latest_costs(product_ids, currency)

        quotation_lines: list[QuotationLine] = []
        for ln in lines:
            hit = prices.get(ln.product_id) if ln.product_id else None
            cost = costs.get(ln.product_id) if ln.product_id else None
            description = f"{ln.description}, {ln.grade}" if ln.grade else ln.description
            assert ln.quantity is not None  # checked above
            assert ln.unit is not None
            quotation_lines.append(
                QuotationLine(
                    line_no=ln.line_no,
                    requirement_line_id=ln.id,
                    product_id=ln.product_id,
                    description=description[:1000],
                    quantity=ln.quantity,
                    unit=ln.unit,
                    packing=ln.packing,
                    unit_price=hit.unit_price if hit else None,
                    discount_pct=Decimal(0),
                    price_source=(
                        (
                            PriceSource.LAST_QUOTATION
                            if hit.source == "quotation"
                            else PriceSource.LAST_SALES_ORDER
                        ).value
                        if hit
                        else PriceSource.NONE.value
                    ),
                    price_source_ref=_price_ref(hit) if hit else None,
                    unit_cost=cost.unit_cost if cost else None,
                    cost_source=CostSource.PURCHASE_ORDER.value if cost else None,
                    cost_source_ref=cost.ref if cost else None,
                    supplier_id=cost.supplier_id if cost else None,
                )
            )

        quotation, _ = await self._insert_quotation(
            Quotation(
                ref=await self._numbering.next("quotation", entity_id=requirement.entity_id),
                entity_id=requirement.entity_id,
                revision=1,
                status=QuotationStatus.DRAFT.value,
                requirement_id=requirement.id,
                customer_id=requirement.customer_id,
                trade_direction=requirement.trade_direction or TradeDirection.EXPORT.value,
                currency=currency,
                incoterm=incoterm.value,
                incoterm_place=requirement.incoterm_place,
                payment_terms=data.payment_terms or requirement.payment_terms,
                valid_until=data.valid_until
                or (clock.now().date() + timedelta(days=DEFAULT_VALIDITY_DAYS)),
            ),
            quotation_lines,
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type="quotation",
            subject_id=quotation.id,
            summary=f"Drafted quotation {quotation.ref} from requirement {requirement.ref}",
            event="quotation.drafted",
            payload={
                "ref": quotation.ref,
                "requirement_id": str(requirement.id),
                "priced_lines": sum(1 for ln in quotation_lines if ln.unit_price is not None),
                "lines": len(quotation_lines),
            },
        )
        return await self.quotation_detail(quotation)

    async def archive(self, requirement_id: uuid.UUID, *, expected_version: int | None) -> None:
        """An enquiry not yet quoted (new or analysing) is archived; one further along is marked
        lost or cancelled with a reason instead (ADR 0089)."""
        requirement = await self._require(requirement_id, lock=True)
        await self._archive_record(
            requirement,
            subject_type=SUBJECT,
            kind="enquiry",
            draft=requirement.status in ARCHIVABLE,
            refused=copy.SALES["requirement_not_new"],
            dependents=await self._sales.queries.requirement_dependents(requirement.id),
            expected_version=expected_version,
        )

    async def restore(self, requirement_id: uuid.UUID) -> RequirementDetail:
        requirement = await self._require(requirement_id, lock=True)
        await self._restore_record(requirement, subject_type=SUBJECT, kind="enquiry")
        await self._r.requirements.flush()
        await self._r.requirements.refresh(requirement)
        return await self._detail(requirement)

    # ------------------------------------------------------------ helpers

    async def _require(self, requirement_id: uuid.UUID, *, lock: bool = False) -> Requirement:
        requirement = await self._r.requirements.get_one(requirement_id, lock=lock)
        if requirement is None:
            raise NotFoundError(
                copy.ORDERS["requirement_not_found"],
                context={"requirement_id": str(requirement_id)},
            )
        return requirement

    async def _reads(self, rows: builtins.list[Requirement]) -> builtins.list[RequirementRead]:
        names = await self._names(r.customer_id for r in rows)
        owners = await self._owner_names(rows)
        return [
            RequirementRead.model_validate(r).model_copy(
                update={
                    "customer_name": names.get(r.customer_id) if r.customer_id else None,
                    "owner_name": owners.get(r.owner_user_id) if r.owner_user_id else None,
                }
            )
            for r in rows
        ]

    # --- #653 enquiry owner: an active member of the workspace; reads carry their name.

    def _members(self) -> MemberDirectory:
        return MemberDirectory(self._r.requirements.db)

    async def _check_owner(self, user_id: uuid.UUID | None) -> None:
        if user_id is not None and user_id not in await self._members().by_ids([user_id]):
            raise UnprocessableError(
                copy.ORDERS["owner_not_member"],
                details={"code": "owner_not_member", "field": "owner_user_id"},
            )

    async def _owner_on_create(self, data: RequirementCreate) -> uuid.UUID | None:
        if "owner_user_id" in data.model_fields_set:
            owner = data.owner_user_id
            if owner is not None and self._ctx.actor_type != ActorType.HUMAN:
                # A system-made enquiry (a lead) never fails because its source's owner left.
                return owner if owner in await self._members().by_ids([owner]) else None
            await self._check_owner(owner)
            return owner
        return self._ctx.actor_id if self._ctx.actor_type == ActorType.HUMAN else None

    async def _owner_names(self, rows: builtins.list[Requirement]) -> dict[uuid.UUID, str]:
        ids = list(dict.fromkeys(r.owner_user_id for r in rows if r.owner_user_id))
        if not ids:
            return {}
        return {uid: m.full_name for uid, m in (await self._members().by_ids(ids)).items()}

    def _owner_filter(self, owner: str | None) -> Literal["none"] | uuid.UUID | None:
        if owner is None:
            return None
        if owner == "none":
            return "none"
        if owner == "me":
            # A caller with no user (an API key) owns nothing: the filter matches no row.
            me = self._ctx.actor_id if self._ctx.actor_type == ActorType.HUMAN else None
            return me or uuid.UUID(int=0)
        try:
            return uuid.UUID(owner)
        except ValueError:
            raise UnprocessableError(
                copy.ORDERS["owner_filter_invalid"],
                details={"code": "owner_filter_invalid", "field": "owner"},
            ) from None

    async def _owner_changed(
        self, requirement: Requirement, before: uuid.UUID | None, after: uuid.UUID | None
    ) -> None:
        await self._r.events.append(
            self._ctx,
            type="requirement.owner_changed",
            subject_type=SUBJECT,
            subject_id=requirement.id,
            payload={
                "ref": requirement.ref,
                "requirement_id": str(requirement.id),
                "from": str(before) if before else None,
                "to": str(after) if after else None,
            },
        )

    # --- end #653

    async def _detail(self, requirement: Requirement) -> RequirementDetail:
        (read,) = await self._reads([requirement])
        lines = await self._r.requirement_lines.for_parent(requirement.id)
        quotations = await self._r.quotations.for_requirement(requirement.id)
        return RequirementDetail(
            **read.model_dump(),
            lines=[RequirementLineRead.model_validate(ln) for ln in lines],
            quotations=[QuotationRevision.model_validate(q) for q in quotations],
        )
