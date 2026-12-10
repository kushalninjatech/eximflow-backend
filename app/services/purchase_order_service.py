"""Purchase orders to suppliers: create (directly, or from a sales order via SalesOrderService),
edit drafts, move through the supplier pipeline. Amounts are costs: hidden from roles that may not
see them (ADR 0025). Import purchase orders (ADR 0139) also carry where the goods come from and go
to, need an Incoterm with its place before they are issued, and list what the destination's rule
packs require (licences, permits, documents)."""

from __future__ import annotations

import builtins
import re
import uuid
from collections.abc import Sequence

from app.core import copy
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource
from app.core.buying_constants import LIVE_BILL_STATUSES, DutySource
from app.core.constants import AuditAction, PartyRole, ProductCategory, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import PurchaseOrderGroupBy, PurchaseOrderStatus
from app.core.rules_constants import ProductFlag, TransportMode
from app.core.tenancy import TenantContext
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.packs.registry import declarations_of, get_pack
from app.repositories.buying import VendorBillRepository
from app.repositories.orders import ListFilters
from app.repositories.sales import ProductFact
from app.rules.requirements import ShipmentFacts as RuleFacts
from app.schemas.buying import DeclarationRef, PurchaseOrderRequirements
from app.schemas.orders import (
    Board,
    PurchaseOrderCreate,
    PurchaseOrderDetail,
    PurchaseOrderLineIn,
    PurchaseOrderRead,
    PurchaseOrderTransition,
    PurchaseOrderUpdate,
)
from app.schemas.pagination import Page
from app.schemas.sales import OrderRequirementFacts
from app.services.numbering_service import NumberingService
from app.services.order_states import (
    PURCHASE_ORDER_OPEN,
    PURCHASE_ORDER_PRICES_EDITABLE,
    PURCHASE_ORDER_TRANSITIONS,
    ensure_transition,
)
from app.services.order_support import (
    BOARD_PER_GROUP,
    DocumentDrafter,
    OrderBase,
    OrderRepositories,
    costs_hidden_error,
    today,
)
from app.services.rule_pack_service import RulePackService

SUBJECT = "purchase_order"
# Header fields that stay editable after the order is issued (PO-04).
OPERATIONAL_FIELDS = frozenset(
    {
        "cargo_ready_date",
        "notes",
        "acknowledged_on",
        # Import logistics and the duty estimate change as the shipment takes shape (ADR 0139).
        "port_of_loading",
        "port_of_discharge",
        "transport_mode",
        "expected_duty_amount",
        "expected_duty_currency",
        "expected_duty_note",
        # Our warehouse or plant the goods go to (ADR 0130 §6).
        "ship_to_location_id",
    }
)
DUTY_FIELDS = frozenset({"expected_duty_amount", "expected_duty_currency", "expected_duty_note"})
UNKNOWN_COUNTRY = "ZZ"
# Statuses in which the supplier's confirmation can be recorded.
ACKNOWLEDGEABLE = frozenset(
    {
        PurchaseOrderStatus.ISSUED.value,
        PurchaseOrderStatus.ACKNOWLEDGED.value,
        PurchaseOrderStatus.IN_PRODUCTION.value,
        PurchaseOrderStatus.READY.value,
    }
)


def build_lines(data: builtins.list[PurchaseOrderLineIn]) -> builtins.list[PurchaseOrderLine]:
    return [
        PurchaseOrderLine(
            line_no=no,
            product_id=ln.product_id,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            packing=ln.packing,
            unit_price=ln.unit_price,
            discount_pct=ln.discount_pct,
        )
        for no, ln in enumerate(data, start=1)
    ]


def product_rule_facts(
    products: Sequence[ProductFact],
) -> tuple[list[str], list[ProductCategory], list[ProductFlag]]:
    """HS codes, categories and flags of an order's products, as the rule engine reads them."""
    hs = sorted(
        {
            digits
            for p in products
            if p.hs_code and re.fullmatch(r"\d{4,12}", digits := re.sub(r"[\s.\-]", "", p.hs_code))
        }
    )
    categories = sorted(
        {
            ProductCategory(p.category)
            for p in products
            if p.category is not None and p.category in ProductCategory.__members__.values()
        }
    )
    flags: set[ProductFlag] = set()
    for p in products:
        if p.is_dg:
            flags.add(ProductFlag.DANGEROUS_GOODS)
        flags.update(ProductFlag(f) for f in p.flags if f in ProductFlag.__members__.values())
    return hs, categories, sorted(flags)


class PurchaseOrderService(OrderBase):
    RESOURCE = SensitiveResource.PURCHASE_ORDER

    def __init__(
        self,
        ctx: TenantContext,
        repos: OrderRepositories,
        numbering: NumberingService,
        *,
        costs_visible: bool,
        drafter: DocumentDrafter | None = None,
        rule_packs: RulePackService | None = None,
        policy: AccessPolicy | None = None,
    ) -> None:
        super().__init__(
            ctx, repos, numbering, costs_visible=costs_visible, drafter=drafter, policy=policy
        )
        self._rule_packs = rule_packs

    async def list(
        self,
        *,
        statuses: builtins.list[PurchaseOrderStatus] | None = None,
        supplier_id: uuid.UUID | None = None,
        sales_order_id: uuid.UUID | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PurchaseOrderRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=supplier_id,
            sales_order_id=sales_order_id,
            q=q,
        )
        rows, next_cursor = await self._r.purchase_orders.search(
            filters, cursor=cursor, limit=limit
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: PurchaseOrderGroupBy,
        statuses: builtins.list[PurchaseOrderStatus] | None = None,
        supplier_id: uuid.UUID | None = None,
        sales_order_id: uuid.UUID | None = None,
        q: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> Board[PurchaseOrderRead]:
        if group_by is PurchaseOrderGroupBy.SUPPLIER and not self._sees(FieldClass.SUPPLIER):
            # Grouping by supplier would show who they are (ADR 0145).
            raise costs_hidden_error()
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=supplier_id,
            sales_order_id=sales_order_id,
            q=q,
        )
        return await self._board(
            stats=await self._r.purchase_orders.group_stats(filters, group_by.value),
            heads=await self._r.purchase_orders.group_heads(filters, group_by.value, per_group),
            group_by=group_by.value,
            statuses=statuses or list(PurchaseOrderStatus),
            show_empty=show_empty,
            per_group=per_group,
            empty_label=copy.ORDERS["no_supplier"],
            totals_visible=self._sees(FieldClass.COST),
            to_reads=self._reads,
        )

    async def get(self, purchase_order_id: uuid.UUID) -> PurchaseOrderDetail:
        return await self.purchase_order_detail(await self._require(purchase_order_id))

    async def create(self, data: PurchaseOrderCreate) -> PurchaseOrderDetail:
        self._ensure_purchase_orders_writable()
        supplier = await self._party(data.supplier_id, PartyRole.SUPPLIER)
        entity_id = data.entity_id
        if data.sales_order_id is not None:
            so = await self._r.sales_orders.get_one(data.sales_order_id)
            if so is None:
                raise NotFoundError(copy.ORDERS["sales_order_not_found"])
            self._ensure_live(so)
            entity_id = entity_id or so.entity_id
        await self._products(ln.product_id for ln in data.lines)
        self._check_line_currency(data.currency, data.lines)
        header = data.model_dump(exclude={"lines"})
        header["order_date"] = header["order_date"] or today()
        header["expected_duty_source"] = (
            DutySource.MANUAL.value if header["expected_duty_amount"] is not None else None
        )
        # The buying entity: the one named, else the sales order's, else the caller's (ADR 0130).
        header["entity_id"] = await self._entity_for(entity_id)
        await self._check_locations(header["entity_id"], data.ship_to_location_id)
        draft = PurchaseOrder(
            ref=await self._numbering.next("purchase_order", entity_id=header["entity_id"]),
            status=PurchaseOrderStatus.DRAFT.value,
            **header,
        )
        await self._check_import(draft, supplier_country=supplier.country)
        po, _ = await self._insert_purchase_order(draft, build_lines(data.lines))
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Created purchase order {po.ref}",
            event="purchase_order.created",
            payload={"ref": po.ref},
        )
        return await self.purchase_order_detail(po)

    async def update(
        self, purchase_order_id: uuid.UUID, data: PurchaseOrderUpdate, *, expected_version: int
    ) -> PurchaseOrderDetail:
        po = await self._require(purchase_order_id, lock=True)
        self._ensure_live(po)
        ensure_version(expected_version, po.version)
        if set(data.model_fields_set) - OPERATIONAL_FIELDS:
            # Prices and the supplier are what a hidden-cost caller can't see: not theirs to set.
            self._ensure_purchase_orders_writable()
            self._ensure_not_terminal("purchase order", po.status, PURCHASE_ORDER_PRICES_EDITABLE)
        else:
            self._ensure_not_terminal("purchase order", po.status, PURCHASE_ORDER_OPEN)
        if data.acknowledged_on is not None and po.status not in ACKNOWLEDGEABLE:
            raise ConflictError(
                copy.SALES["ack_status"], details={"code": "ack_status", "status": po.status}
            )
        before = PurchaseOrderRead.model_validate(po).model_dump(mode="json")
        changes = data.model_dump(exclude_unset=True, exclude={"lines"})
        await self._check_locations(po.entity_id, changes.get("ship_to_location_id"))
        for field, value in changes.items():
            setattr(po, field, value)
        if DUTY_FIELDS & set(changes):
            # A person's estimate; import-core writes `declaration` from the declaration.
            if (po.expected_duty_amount is None) != (po.expected_duty_currency is None):
                raise UnprocessableError(
                    copy.BUYING["duty_currency"], details={"code": "duty_currency"}
                )
            po.expected_duty_source = (
                DutySource.MANUAL.value if po.expected_duty_amount is not None else None
            )
            if po.expected_duty_amount is None:
                po.expected_duty_note = None
        if {"origin_country", "destination_country"} & set(changes):
            supplier = await self._party(po.supplier_id, PartyRole.SUPPLIER)
            await self._check_import(po, supplier_country=supplier.country)
        acknowledged = (
            data.acknowledged_on is not None and po.status == PurchaseOrderStatus.ISSUED.value
        )
        if acknowledged:
            # Recording the supplier's confirmation moves an issued order on (PO-04).
            ensure_transition(
                "purchase order",
                PURCHASE_ORDER_TRANSITIONS,
                PurchaseOrderStatus.ISSUED,
                PurchaseOrderStatus.ACKNOWLEDGED,
            )
            po.status = PurchaseOrderStatus.ACKNOWLEDGED.value
        lines = await self._r.purchase_order_lines.for_parent(po.id)
        if data.lines is not None:
            await self._products(ln.product_id for ln in data.lines)
            self._check_line_currency(po.currency, data.lines)
            new = build_lines(data.lines)
            for ln in new:
                ln.tenant_id = self._ctx.tenant_id
                ln.purchase_order_id = po.id
            lines = await self._r.purchase_order_lines.replace(po.id, new)
        self._reprice(po, lines)
        self._touch(po)
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        after = PurchaseOrderRead.model_validate(po).model_dump(mode="json")
        diff = changes_between(before, after)
        if data.lines is not None:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Updated purchase order {po.ref}",
            event="purchase_order.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        if acknowledged:
            await self._r.events.append(
                self._ctx,
                type="purchase_order.acknowledged",
                subject_type=SUBJECT,
                subject_id=po.id,
                payload={
                    "ref": po.ref,
                    "from": PurchaseOrderStatus.ISSUED.value,
                    "to": PurchaseOrderStatus.ACKNOWLEDGED.value,
                    "acknowledged_on": po.acknowledged_on.isoformat()
                    if po.acknowledged_on
                    else None,
                },
            )
        return await self.purchase_order_detail(po)

    async def transition(
        self,
        purchase_order_id: uuid.UUID,
        data: PurchaseOrderTransition,
        *,
        expected_version: int | None,
    ) -> PurchaseOrderDetail:
        po = await self._require(purchase_order_id, lock=True)
        self._ensure_live(po)
        if expected_version is not None:
            ensure_version(expected_version, po.version)
        current = PurchaseOrderStatus(po.status)
        ensure_transition(
            "purchase order", PURCHASE_ORDER_TRANSITIONS, current, data.to, reason=data.reason
        )
        if data.to is PurchaseOrderStatus.ISSUED and po.trade_direction == TradeDirection.IMPORT:
            # An import is bought on an Incoterm with its named place (ADR 0139 §1).
            if po.incoterm is None:
                raise ConflictError(
                    copy.BUYING["incoterm_required"], details={"code": "incoterm_required"}
                )
            self._ensure_named_place(po.incoterm, po.incoterm_place)
        if data.to is PurchaseOrderStatus.CANCELLED:
            await self._ensure_cancellable(po)
        po.status = data.to.value
        if data.reason:
            po.status_reason = data.reason
        self._touch(po)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Purchase order {po.ref}: {current.value} → {data.to.value}",
            event=f"purchase_order.{data.to.value}",
            payload={
                "ref": po.ref,
                "from": current.value,
                "to": data.to.value,
                "reason": data.reason,
            },
            changes={"status": {"from": current.value, "to": data.to.value}},
        )
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        return await self.purchase_order_detail(po)

    async def archive(self, purchase_order_id: uuid.UUID, *, expected_version: int | None) -> None:
        """A draft is archived; an issued order is cancelled with a reason instead (ADR 0089)."""
        po = await self._require(purchase_order_id, lock=True)
        await self._archive_record(
            po,
            subject_type=SUBJECT,
            kind="purchase order",
            draft=po.status == PurchaseOrderStatus.DRAFT.value,
            refused=copy.SALES["not_a_draft"].format(kind="purchase order"),
            dependents=[],
            expected_version=expected_version,
        )

    async def restore(self, purchase_order_id: uuid.UUID) -> PurchaseOrderDetail:
        """Bring an archived draft back, unless its order lines were ordered again meanwhile."""
        po = await self._require(purchase_order_id, lock=True)
        if po.archived_at is not None:
            lines = await self._r.purchase_order_lines.for_parent(po.id)
            sales_lines = [ln.sales_order_line_id for ln in lines if ln.sales_order_line_id]
            if await self._r.purchase_order_lines.ordered_sales_lines(sales_lines):
                raise ConflictError(
                    copy.SALES["lines_reordered"], details={"code": "lines_reordered"}
                )
        await self._restore_record(po, subject_type=SUBJECT, kind="purchase order")
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        return await self.purchase_order_detail(po)

    # ------------------------------------------------------------ import purchase orders

    async def requirements(
        self, purchase_order_id: uuid.UUID, *, mode: TransportMode | None = None
    ) -> PurchaseOrderRequirements:
        """Documents, licences and permits the destination's rule packs require for this import
        (the same engine as a sales order's, ADR 0032; never a model), and the destination
        pack's import declarations."""
        if self._rule_packs is None:  # pragma: no cover - wiring error
            raise RuntimeError("rule packs are not wired for this service")
        po = await self._require(purchase_order_id)
        if po.trade_direction != TradeDirection.IMPORT:
            raise ConflictError(copy.BUYING["only_imports"], details={"code": "not_an_import"})
        lines = await self._r.purchase_order_lines.for_parent(po.id)
        products = await self._sales.queries.product_facts([ln.product_id for ln in lines])
        hs, categories, flags = product_rule_facts(products)
        destination = po.destination_country or await self._home_country(po.entity_id)
        transport = mode or (TransportMode(po.transport_mode) if po.transport_mode else None)
        facts = RuleFacts(
            trade_direction=TradeDirection.IMPORT,
            origin_country=po.origin_country or UNKNOWN_COUNTRY,
            destination_country=destination,
            transport_mode=transport or TransportMode.SEA,
            incoterm=po.incoterm,
            hs_codes=hs,
            product_categories=categories,
            product_flags=flags,
            on_date=po.cargo_ready_date,
        )
        preview = await self._rule_packs.preview(facts)
        pack = get_pack(destination)
        return PurchaseOrderRequirements(
            purchase_order_id=po.id,
            source=preview.source,
            packs=preview.packs,
            facts=OrderRequirementFacts(
                trade_direction=facts.trade_direction.value,
                origin_country=facts.origin_country,
                destination_country=facts.destination_country,
                transport_mode=facts.transport_mode.value,
                incoterm=facts.incoterm,
                payment_method=None,
                lc_present=None,
                hs_codes=list(facts.hs_codes),
                product_categories=[c.value for c in facts.product_categories],
                product_flags=[f.value for f in facts.product_flags],
                on_date=preview.on_date,
            ),
            documents=list(preview.documents),
            declarations=[
                DeclarationRef(code=d.code, name=d.name, system=d.system)
                for d in declarations_of(pack, TradeDirection.IMPORT)
            ],
        )

    async def _home_country(self, entity_id: uuid.UUID | None = None) -> str:
        """The buying entity's country (ADR 0130), else the workspace's."""
        if entity_id is not None and self._r.entities is not None:
            entity = await self._r.entities.get(entity_id)
            if entity is not None:
                return entity.country
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        return (tenant.country if tenant is not None else None) or UNKNOWN_COUNTRY

    async def _check_import(self, po: PurchaseOrder, *, supplier_country: str | None) -> None:
        """An import comes from a supplier abroad: origin defaults to the supplier's country,
        destination to the buying entity's (ADR 0130; the workspace's for the default entity), and
        the two must differ (ADR 0139 §1)."""
        if po.trade_direction != TradeDirection.IMPORT:
            return
        po.origin_country = po.origin_country or supplier_country
        if po.destination_country is None:
            home = await self._home_country(po.entity_id)
            po.destination_country = None if home == UNKNOWN_COUNTRY else home
        if po.origin_country is None:
            raise UnprocessableError(
                copy.BUYING["origin_required"], details={"code": "origin_required"}
            )
        if po.destination_country is None:
            raise UnprocessableError(
                copy.BUYING["destination_required"], details={"code": "destination_required"}
            )
        if po.origin_country == po.destination_country:
            raise UnprocessableError(
                copy.BUYING["not_an_import"], details={"code": "not_an_import"}
            )

    async def _ensure_cancellable(self, po: PurchaseOrder) -> None:
        """Goods received or bills recorded: undo those first (ADR 0139 §4)."""
        lines = await self._r.purchase_order_lines.for_parent(po.id)
        if any(ln.received_qty > 0 for ln in lines):
            raise ConflictError(copy.BUYING["po_has_receipts"], details={"code": "po_has_receipts"})
        bills = await VendorBillRepository(self._r.purchase_orders.db).live_for_purchase_order(
            po.id, statuses=[s.value for s in LIVE_BILL_STATUSES]
        )
        if bills:
            raise ConflictError(
                copy.BUYING["po_has_bills"],
                details={"code": "po_has_bills", "refs": [b.ref for b in bills[:5]]},
            )

    async def _require(self, purchase_order_id: uuid.UUID, *, lock: bool = False) -> PurchaseOrder:
        po = await self._r.purchase_orders.get_one(purchase_order_id, lock=lock)
        if po is None:
            raise NotFoundError(
                copy.ORDERS["purchase_order_not_found"],
                context={"purchase_order_id": str(purchase_order_id)},
            )
        return po

    async def _reads(self, rows: builtins.list[PurchaseOrder]) -> builtins.list[PurchaseOrderRead]:
        names = await self._names(r.supplier_id for r in rows)
        return [self.purchase_order_read(r, names) for r in rows]
