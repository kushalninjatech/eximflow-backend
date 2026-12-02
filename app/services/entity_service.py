"""Legal entities of a workspace (SET-18; ADR 0130): their profiles, members limited to some of
them, their numbering series, inter-company trades and the group summary.

The default entity mirrors the workspace's company profile: editing one edits the other. Managing
entities needs an unrestricted member (one not limited to some entities).
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole, Role, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.order_constants import PricingStatus, SalesOrderStatus
from app.core.permissions import Permission
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.core.tenancy import TenantContext
from app.models.entity import IntercompanyLink, LegalEntity
from app.models.party import Party
from app.models.tenant import Tenant
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import (
    IntercompanyRepository,
    LegalEntityRepository,
    MembershipEntityRepository,
)
from app.repositories.identity import TenantRepository
from app.repositories.orders import SalesOrderLineRepository, SalesOrderRepository
from app.repositories.party import PartyRepository
from app.repositories.payments import FxRateRepository
from app.schemas.activity import NumberingSeriesRead, NumberingSeriesWrite
from app.schemas.entity import (
    ConsolidatedAmount,
    EntityCreate,
    EntityDetail,
    EntityRead,
    EntitySummary,
    EntityUpdate,
    GroupSummary,
    IntercompanyLinkRead,
    IntercompanyPurchaseOrderCreate,
    MemberEntitiesRead,
    MemberEntitiesWrite,
    SummaryAmount,
)
from app.schemas.orders import PurchaseOrderCreate, PurchaseOrderDetail, PurchaseOrderLineIn
from app.schemas.pagination import Page
from app.services.company_service import registration_read
from app.services.fx_convert import Converter
from app.services.numbering_service import NumberingService
from app.services.payments.matching import FxRate
from app.services.purchase_order_service import PurchaseOrderService
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable

SUBJECT = "legal_entity"
# Profile fields the default entity shares with the workspace (tenants row).
MIRRORED = (
    "legal_name",
    "trade_name",
    "registered_address",
    "country",
    "base_currency",
    "timezone",
    "fiscal_year_start_month",
)
# Orders that are agreed enough to raise the inter-company purchase order from.
INTERCOMPANY_FROM = frozenset(
    {
        SalesOrderStatus.PI_ISSUED.value,
        SalesOrderStatus.CONFIRMED.value,
        SalesOrderStatus.PARTIALLY_SHIPPED.value,
    }
)
MEASURES = ("open_sales_orders", "open_purchase_orders", "receivables")


def mirror_tenant_to_entity(tenant: Tenant, entity: LegalEntity) -> dict[str, Any]:
    """Copy the workspace profile onto its default entity; returns what changed."""
    values: dict[str, Any] = {
        "legal_name": tenant.legal_name or tenant.name,
        "trade_name": tenant.trade_name,
        "registered_address": tenant.registered_address,
        "country": tenant.country,
        "base_currency": tenant.base_currency,
        "timezone": tenant.timezone,
        "fiscal_year_start_month": tenant.fiscal_year_start_month,
    }
    changed = {}
    for field, value in values.items():
        if getattr(entity, field) != value:
            changed[field] = {"from": jsonable(getattr(entity, field)), "to": jsonable(value)}
            setattr(entity, field, value)
    return changed


class EntityService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        entities: LegalEntityRepository,
        members: MembershipEntityRepository,
        intercompany: IntercompanyRepository,
        parties: PartyRepository,
        tenants: TenantRepository,
        sales_orders: SalesOrderRepository,
        sales_order_lines: SalesOrderLineRepository,
        fx_rates: FxRateRepository,
        numbering: NumberingService,
        audit: AuditRepository,
        events: EventRepository,
        purchase_orders: PurchaseOrderService | None = None,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._entities = entities
        self._members = members
        self._intercompany = intercompany
        self._parties = parties
        self._tenants = tenants
        self._sales_orders = sales_orders
        self._sales_order_lines = sales_order_lines
        self._fx_rates = fx_rates
        self._numbering = numbering
        self._audit = audit
        self._events = events
        self._purchase_orders = purchase_orders
        self._permissions = permissions

    # ================================================================ entities

    async def list(
        self,
        *,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[EntityRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        scope = self._ctx.entity_scope
        rows, next_cursor = await self._entities.search(
            ids=sorted(scope) if scope is not None else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[self._read(r) for r in rows], next_cursor=next_cursor)

    async def get(self, entity_id: uuid.UUID) -> EntityDetail:
        entity = await self._visible(entity_id)
        return await self._detail(entity)

    async def create(self, data: EntityCreate) -> EntityDetail:
        self._ensure_unrestricted()
        await self._check_code(data.code, exclude=None)
        values = data.model_dump(mode="json", exclude={"party_id"})
        entity = LegalEntity(
            tenant_id=self._ctx.tenant_id,
            is_default=False,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
            **values,
        )
        entity.party_id = await self._party_for(entity, data.party_id, exclude=None)
        entity = await self._entities.add(entity)
        read = self._read(entity)
        await self._log(
            entity,
            AuditAction.CREATE,
            copy.ENTITIES["created"].format(code=entity.code),
            "legal_entity.created",
            changes_between({}, read.model_dump(mode="json"), fields=values),
        )
        return await self._detail(entity)

    async def update(
        self, entity_id: uuid.UUID, data: EntityUpdate, *, expected_version: int
    ) -> EntityDetail:
        self._ensure_unrestricted()
        entity = await self._require(entity_id, lock=True)
        ensure_version(expected_version, entity.version)
        changes = data.model_dump(mode="json", exclude_unset=True, exclude={"is_default"})
        if "code" in changes and changes["code"] != entity.code:
            await self._check_code(changes["code"], exclude=entity.id)
        if "party_id" in changes:
            changes["party_id"] = (
                await self._party_for(entity, data.party_id, exclude=entity.id)
                if data.party_id is not None
                else None
            )
        before = self._read(entity).model_dump(mode="json")
        for field, value in changes.items():
            setattr(entity, field, value)
        diff: dict[str, Any] = {}
        if data.is_default and not entity.is_default:
            diff["is_default"] = await self._make_default(entity)
        entity.version += 1
        entity.updated_by = self._ctx.actor_id
        await self._entities.flush()
        await self._entities.refresh(entity)
        if entity.is_default:
            await self._mirror_to_tenant(entity)
        diff.update(
            changes_between(before, self._read(entity).model_dump(mode="json"), fields=changes)
        )
        if diff:
            await self._log(
                entity,
                AuditAction.UPDATE,
                copy.ENTITIES["updated"].format(code=entity.code),
                "legal_entity.updated",
                diff,
            )
        return await self._detail(entity)

    async def archive(self, entity_id: uuid.UUID, *, expected_version: int) -> None:
        self._ensure_unrestricted()
        entity = await self._require(entity_id, lock=True)
        ensure_version(expected_version, entity.version)
        if entity.is_default:
            raise ConflictError(
                copy.ENTITIES["default_archive"], details={"code": "entity_default"}
            )
        ensure_no_dependents(await self._entities.dependents(entity.id))
        entity.archived_at = clock.now()
        entity.version += 1
        entity.updated_by = self._ctx.actor_id
        await self._entities.flush()
        await self._log(
            entity,
            AuditAction.ARCHIVE,
            copy.ENTITIES["archived_summary"].format(code=entity.code),
            "legal_entity.archived",
            {"archived_at": {"from": None, "to": jsonable(entity.archived_at)}},
        )

    async def mirror_from_tenant(self) -> None:
        """After the workspace profile changed: copy it onto the default entity."""
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            return
        entity = await self._entities.default()
        changed = mirror_tenant_to_entity(tenant, entity)
        if changed:
            entity.version += 1
            await self._entities.flush()

    # ================================================================ members' entities

    async def member_entities(self, member_id: uuid.UUID) -> MemberEntitiesRead:
        membership = await self._members.membership(member_id)
        if membership is None:
            raise NotFoundError(copy.ENTITIES["member_not_found"])
        ids = await self._members.for_membership(member_id)
        return MemberEntitiesRead(
            member_id=member_id,
            entity_ids=ids,
            restricted=bool(ids) and membership.role != Role.OWNER.value,
            home_entity_id=ids[0] if ids else None,
        )

    async def set_member_entities(
        self, member_id: uuid.UUID, data: MemberEntitiesWrite
    ) -> MemberEntitiesRead:
        self._ensure_unrestricted()
        membership = await self._members.membership(member_id)
        if membership is None:
            raise NotFoundError(copy.ENTITIES["member_not_found"])
        ids = list(dict.fromkeys(data.entity_ids or []))
        if ids and membership.role == Role.OWNER.value:
            raise UnprocessableError(
                copy.ENTITIES["owner_unrestricted"], details={"code": "owner_unrestricted"}
            )
        found = await self._entities.by_ids(ids)
        missing = [i for i in ids if i not in found or found[i].archived_at is not None]
        if missing:
            raise UnprocessableError(
                copy.ENTITIES["not_found"],
                details={"code": "entity_not_found", "entity_ids": [str(i) for i in missing]},
            )
        before = await self._members.for_membership(member_id)
        await self._members.replace(self._ctx.tenant_id, member_id, ids)
        codes = ", ".join(found[i].code for i in ids) or copy.ENTITIES["members_all"]
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="membership",
            subject_id=member_id,
            summary=copy.ENTITIES["members_set"].format(name=str(member_id)[:8], entities=codes),
            changes={
                "entity_ids": {
                    "from": [str(i) for i in before],
                    "to": [str(i) for i in ids],
                }
            },
        )
        await self._events.append(
            self._ctx,
            type="membership.entities_changed",
            subject_type="membership",
            subject_id=member_id,
            payload={"entity_ids": [str(i) for i in ids]},
        )
        return await self.member_entities(member_id)

    # ================================================================ numbering

    async def numbering_series(self, entity_id: uuid.UUID) -> builtins.list[NumberingSeriesRead]:
        await self._visible(entity_id)
        return await self._numbering.list_for_entity(entity_id)

    async def put_numbering_series(
        self,
        entity_id: uuid.UUID,
        key: str,
        data: NumberingSeriesWrite,
        *,
        expected_version: int | None,
    ) -> NumberingSeriesRead:
        self._ensure_unrestricted()
        await self._require(entity_id)
        return await self._numbering.upsert(
            key, data, expected_version=expected_version, entity_id=entity_id
        )

    # ================================================================ inter-company

    async def intercompany_purchase_order(
        self, sales_order_id: uuid.UUID, data: IntercompanyPurchaseOrderCreate
    ) -> PurchaseOrderDetail:
        """The buying entity's mirror purchase order of an inter-company sale (ADR 0130 §5)."""
        assert self._purchase_orders is not None, "inter-company orders need the PO service"
        so = await self._sales_orders.get_one(sales_order_id, lock=True)
        if so is None or so.archived_at is not None:
            raise NotFoundError(copy.ORDERS["sales_order_not_found"])
        existing = await self._intercompany.by_sales_order(so.id)
        if existing is not None:
            linked = (await self._intercompany.orders([], [existing.purchase_order_id]))[1]
            found = linked.get(existing.purchase_order_id)
            ref = found.ref if found is not None else ""
            raise ConflictError(
                copy.ENTITIES["intercompany_exists"].format(ref=ref),
                details={
                    "code": "intercompany_exists",
                    "purchase_order_id": str(existing.purchase_order_id),
                },
            )
        buyer = await self._entities.by_party(so.customer_id)
        if buyer is None:
            raise ConflictError(
                copy.ENTITIES["intercompany_not"], details={"code": "intercompany_not"}
            )
        if buyer.id == so.entity_id:
            raise ConflictError(
                copy.ENTITIES["intercompany_same"], details={"code": "intercompany_same"}
            )
        if so.status not in INTERCOMPANY_FROM:
            raise ConflictError(
                copy.ENTITIES["intercompany_status"],
                details={"code": "intercompany_status", "status": so.status},
            )
        if so.pricing_status != PricingStatus.COMPLETE.value:
            raise ConflictError(
                copy.ENTITIES["intercompany_unpriced"], details={"code": "intercompany_unpriced"}
            )
        seller = await self._entities.get(so.entity_id)
        assert seller is not None
        if seller.party_id is None:
            raise ConflictError(
                copy.ENTITIES["intercompany_no_party"].format(code=seller.code),
                details={"code": "intercompany_no_party"},
            )
        lines = [
            ln
            for ln in await self._sales_order_lines.for_parent(so.id)
            if ln.quantity - ln.cancelled_qty > 0
        ]
        po = await self._purchase_orders.create(
            PurchaseOrderCreate(
                supplier_id=seller.party_id,
                entity_id=buyer.id,
                # Across borders the buyer imports (ADR 0139); two entities of one country trade
                # like any local supply.
                trade_direction=(
                    TradeDirection.IMPORT
                    if seller.country != buyer.country
                    else TradeDirection.EXPORT
                ),
                currency=so.currency,
                incoterm=so.incoterm,
                incoterm_place=so.incoterm_place,
                insurance_cover_pct=so.insurance_cover_pct,
                freight_amount=so.freight_amount,
                insurance_amount=so.insurance_amount,
                discount_pct=so.discount_pct,
                discount_amount=so.discount_amount,
                order_date=data.order_date,
                cargo_ready_date=data.cargo_ready_date,
                payment_terms=so.payment_terms,
                notes=data.notes or f"Inter-company purchase for sales order {so.ref}",
                lines=[
                    PurchaseOrderLineIn(
                        product_id=ln.product_id,
                        description=ln.description,
                        quantity=ln.quantity - ln.cancelled_qty,
                        unit=ln.unit,
                        unit_price=ln.unit_price,
                        discount_pct=ln.discount_pct,
                        packing=ln.packing,
                    )
                    for ln in lines
                ],
            )
        )
        link = await self._intercompany.add(
            IntercompanyLink(
                tenant_id=self._ctx.tenant_id,
                sales_order_id=so.id,
                purchase_order_id=po.id,
                seller_entity_id=seller.id,
                buyer_entity_id=buyer.id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        summary = copy.ENTITIES["intercompany_summary"].format(po=po.ref, so=so.ref)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type="sales_order",
            subject_id=so.id,
            summary=summary,
            changes={"intercompany_purchase_order_id": {"from": None, "to": str(po.id)}},
        )
        await self._events.append(
            self._ctx,
            type="intercompany.linked",
            subject_type="sales_order",
            subject_id=so.id,
            payload={
                "link_id": str(link.id),
                "sales_order_ref": so.ref,
                "purchase_order_id": str(po.id),
                "purchase_order_ref": po.ref,
                "seller_entity_id": str(seller.id),
                "buyer_entity_id": str(buyer.id),
            },
        )
        return po

    async def intercompany_links(
        self,
        *,
        entity_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[IntercompanyLinkRead]:
        rows, next_cursor = await self._intercompany.search(
            entity_id=entity_id, cursor=cursor, limit=limit
        )
        scope = self._ctx.entity_scope
        if scope is not None:
            rows = [r for r in rows if r.seller_entity_id in scope or r.buyer_entity_id in scope]
        sales, purchases = await self._intercompany.orders(
            [r.sales_order_id for r in rows], [r.purchase_order_id for r in rows]
        )
        entities = await self._entities.by_ids(
            list({e for r in rows for e in (r.seller_entity_id, r.buyer_entity_id)})
        )
        items = []
        for r in rows:
            so, po = sales.get(r.sales_order_id), purchases.get(r.purchase_order_id)
            if so is None or po is None:
                continue
            items.append(
                IntercompanyLinkRead(
                    id=r.id,
                    sales_order_id=so.id,
                    sales_order_ref=so.ref,
                    purchase_order_id=po.id,
                    purchase_order_ref=po.ref,
                    seller_entity_id=r.seller_entity_id,
                    seller_entity_code=entities[r.seller_entity_id].code,
                    buyer_entity_id=r.buyer_entity_id,
                    buyer_entity_code=entities[r.buyer_entity_id].code,
                    currency=so.currency,
                    total_amount=so.total_amount,
                    created_at=r.created_at,
                    created_by=r.created_by,
                )
            )
        return Page(items=items, next_cursor=next_cursor)

    # ================================================================ group summary

    async def group_summary(self) -> GroupSummary:
        """Per entity: open sales and purchase orders and receivables, external and
        inter-company; consolidated: external amounts only, in the workspace base currency."""
        tenant = await self._tenants.get(self._ctx.tenant_id)
        assert tenant is not None
        entities = await self._entities.all_live()
        scope = self._ctx.entity_scope
        if scope is not None:
            entities = [e for e in entities if e.id in scope]
        totals = await self._intercompany.totals(await self._entities.party_ids())
        on = clock.now().date()
        currencies = sorted({t.currency for t in totals} | {tenant.base_currency})
        rates = await self._fx_rates.around(currencies, on=on, max_age_days=FX_MAX_AGE_DAYS)
        converter = Converter(
            [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rates],
            tenant.base_currency,
            on,
        )
        by_entity: dict[uuid.UUID, dict[str, builtins.list[SummaryAmount]]] = defaultdict(
            lambda: defaultdict(list)
        )
        consolidated: dict[str, Decimal] = {m: Decimal(0) for m in MEASURES}
        unconverted: dict[str, builtins.list[SummaryAmount]] = defaultdict(list)
        visible = {e.id for e in entities}
        for t in totals:
            if t.entity_id not in visible:
                continue
            amount = SummaryAmount(
                currency=t.currency, external=t.external, intercompany=t.intercompany
            )
            by_entity[t.entity_id][t.measure].append(amount)
            if t.external == 0:
                continue
            converted = converter.convert(t.external, t.currency)
            if converted is None:
                unconverted[t.measure].append(amount)
            else:
                consolidated[t.measure] += converted.amount
        return GroupSummary(
            base_currency=tenant.base_currency,
            as_of=on,
            entities=[
                EntitySummary(
                    entity_id=e.id,
                    code=e.code,
                    base_currency=e.base_currency,
                    open_sales_orders=by_entity[e.id]["open_sales_orders"],
                    open_purchase_orders=by_entity[e.id]["open_purchase_orders"],
                    receivables=by_entity[e.id]["receivables"],
                )
                for e in entities
            ],
            consolidated=[
                ConsolidatedAmount(
                    measure=m, amount=consolidated[m], unconverted=unconverted.get(m, [])
                )
                for m in MEASURES
            ],
        )

    # ================================================================ helpers

    def _ensure_unrestricted(self) -> None:
        if self._ctx.entity_scope is not None:
            raise PermissionDeniedError(
                copy.ENTITIES["restricted"], details={"code": "entity_restricted"}
            )

    async def _visible(self, entity_id: uuid.UUID) -> LegalEntity:
        scope = self._ctx.entity_scope
        entity = await self._entities.get(entity_id)
        if entity is None or (scope is not None and entity.id not in scope):
            raise NotFoundError(copy.ENTITIES["not_found"], context={"id": str(entity_id)})
        return entity

    async def _require(self, entity_id: uuid.UUID, *, lock: bool = False) -> LegalEntity:
        entity = await (
            self._entities.get_for_update(entity_id) if lock else self._entities.get(entity_id)
        )
        if entity is None:
            raise NotFoundError(copy.ENTITIES["not_found"], context={"id": str(entity_id)})
        if entity.archived_at is not None:
            raise ConflictError(copy.ENTITIES["archived"], details={"code": "subject_archived"})
        return entity

    async def _check_code(self, code: str, *, exclude: uuid.UUID | None) -> None:
        if await self._entities.by_code(code, exclude=exclude) is not None:
            raise ConflictError(
                copy.ENTITIES["code_taken"].format(code=code),
                details={"code": "entity_code_taken"},
            )

    async def _party_for(
        self, entity: LegalEntity, party_id: uuid.UUID | None, *, exclude: uuid.UUID | None
    ) -> uuid.UUID:
        """The party standing for the entity: the one given (live, not another entity's), else
        a new customer-and-supplier party from the entity's name and country."""
        if party_id is not None:
            party = await self._parties.get(party_id)
            if party is None or party.archived_at is not None:
                raise UnprocessableError(
                    copy.ENTITIES["party_not_found"], details={"code": "party_not_found"}
                )
            other = await self._entities.by_party(party_id, exclude=exclude)
            if other is not None:
                raise ConflictError(
                    copy.ENTITIES["party_taken"].format(code=other.code),
                    details={"code": "entity_party_taken"},
                )
            return party_id
        party = await self._parties.add(
            Party(
                tenant_id=self._ctx.tenant_id,
                legal_name=entity.legal_name,
                display_name=entity.trade_name,
                roles=[PartyRole.CUSTOMER.value, PartyRole.SUPPLIER.value],
                country=entity.country,
                default_currency=entity.base_currency,
                tax_ids=[],
                email_domains=[],
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type="party",
            subject_id=party.id,
            summary=f"Added {party.legal_name} (stands for entity {entity.code})",
            changes={"legal_name": {"from": None, "to": party.legal_name}},
        )
        await self._events.append(
            self._ctx,
            type="party.created",
            subject_type="party",
            subject_id=party.id,
            payload={"legal_name": party.legal_name, "roles": party.roles},
        )
        return party.id

    async def _make_default(self, entity: LegalEntity) -> dict[str, Any]:
        if entity.archived_at is not None:
            raise ConflictError(copy.ENTITIES["archived"], details={"code": "subject_archived"})
        previous = await self._entities.default()
        previous.is_default = False
        previous.version += 1
        await self._entities.flush()
        entity.is_default = True
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=previous.id,
            summary=copy.ENTITIES["default_set"].format(code=entity.code),
            changes={"is_default": {"from": True, "to": False}},
        )
        return {"from": False, "to": True}

    async def _mirror_to_tenant(self, entity: LegalEntity) -> None:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            return
        tenant.legal_name = entity.legal_name
        tenant.trade_name = entity.trade_name
        tenant.registered_address = entity.registered_address
        tenant.country = entity.country
        tenant.base_currency = entity.base_currency
        tenant.timezone = entity.timezone
        tenant.fiscal_year_start_month = entity.fiscal_year_start_month
        await self._tenants.flush()

    async def _detail(self, entity: LegalEntity) -> EntityDetail:
        locations, accounts = await self._entities.counts(entity.id)
        return EntityDetail(
            **self._read(entity).model_dump(),
            registrations=[
                registration_read(r) for r in await self._entities.registrations(entity.id)
            ],
            location_count=locations,
            bank_account_count=accounts,
        )

    @staticmethod
    def _read(entity: LegalEntity) -> EntityRead:
        read = EntityRead.model_validate(entity)
        read.pack = get_pack(entity.country).code
        return read

    async def _log(
        self,
        entity: LegalEntity,
        action: AuditAction,
        summary: str,
        event: str,
        changes: dict[str, Any] | None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=entity.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=entity.id,
            payload={"code": entity.code, "country": entity.country},
        )
