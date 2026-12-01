"""Legal entities, members' entities, inter-company links and locations (ADR 0130).

Tenant-scoped by RLS. A restricted member's entity filter (`app.db.entities`) applies to the
entity-scoped models here (locations); `legal_entities` itself is not entity-scoped, so the
services decide which entities a member may see.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Uuid, cast, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.order_constants import PurchaseOrderStatus, SalesOrderStatus
from app.core.payment_constants import OPEN_INVOICE_STATUSES
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.subjects import SubjectType
from app.db.base import Base
from app.db.entities import ENTITY_SCOPE_OPTION
from app.models.company import CompanyBankAccount, CompanyRegistration
from app.models.entity import IntercompanyLink, LegalEntity, Location, MembershipEntity
from app.models.membership import Membership
from app.models.numbering import NumberingSeries
from app.models.orders import PurchaseOrder, Quotation, Requirement, SalesOrder
from app.models.payments import Invoice, PaymentReceived
from app.models.shipment import Shipment
from app.repositories.archive import SAMPLE, Dependents
from app.repositories.base import BaseRepository

_OPEN_SALES = [
    s.value
    for s in SalesOrderStatus
    if s not in (SalesOrderStatus.CLOSED, SalesOrderStatus.CANCELLED)
]
_OPEN_PURCHASES = [
    s.value
    for s in PurchaseOrderStatus
    if s not in (PurchaseOrderStatus.CLOSED, PurchaseOrderStatus.CANCELLED)
]
_OPEN_INVOICES = [s.value for s in OPEN_INVOICE_STATUSES]
# (kind, model, reference column, conditions) of one dependents check.
type _Check = tuple[SubjectType, type[Base], Any, Sequence[Any]]


def current_entity_id() -> ColumnElement[uuid.UUID]:
    """SQL for the entity new records default to: the caller's chosen entity (`app.entity_id`),
    else the workspace's default entity (created on demand, migration 0070)."""
    chosen = cast(func.nullif(func.current_setting("app.entity_id", True), ""), Uuid)
    tenant = cast(func.nullif(func.current_setting("app.tenant_id", True), ""), Uuid)
    return func.coalesce(chosen, func.default_legal_entity(tenant))


class LegalEntityRepository(BaseRepository[LegalEntity]):
    model = LegalEntity

    async def get_live(self, entity_id: uuid.UUID, *, lock: bool = False) -> LegalEntity | None:
        stmt = select(LegalEntity).where(
            LegalEntity.id == entity_id, LegalEntity.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def default(self) -> LegalEntity:
        """The workspace's default entity (created from the company profile if missing)."""
        tenant = cast(func.nullif(func.current_setting("app.tenant_id", True), ""), Uuid)
        entity_id = (await self.db.execute(select(func.default_legal_entity(tenant)))).scalar_one()
        entity = await self.db.get(LegalEntity, entity_id)
        assert entity is not None
        return entity

    async def current_id(self) -> uuid.UUID:
        """The entity new records of this caller default to."""
        return (await self.db.execute(select(current_entity_id()))).scalar_one()

    async def by_code(self, code: str, *, exclude: uuid.UUID | None = None) -> LegalEntity | None:
        stmt = select(LegalEntity).where(
            LegalEntity.archived_at.is_(None), LegalEntity.code == code
        )
        if exclude is not None:
            stmt = stmt.where(LegalEntity.id != exclude)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_party(
        self, party_id: uuid.UUID, *, exclude: uuid.UUID | None = None
    ) -> LegalEntity | None:
        stmt = select(LegalEntity).where(
            LegalEntity.archived_at.is_(None), LegalEntity.party_id == party_id
        )
        if exclude is not None:
            stmt = stmt.where(LegalEntity.id != exclude)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def all_live(self) -> builtins.list[LegalEntity]:
        stmt = (
            select(LegalEntity)
            .where(LegalEntity.archived_at.is_(None))
            .order_by(LegalEntity.is_default.desc(), LegalEntity.code)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        ids: Sequence[uuid.UUID] | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[LegalEntity], str | None]:
        stmt = select(LegalEntity)
        if not include_archived:
            stmt = stmt.where(LegalEntity.archived_at.is_(None))
        if ids is not None:
            stmt = stmt.where(LegalEntity.id.in_(ids))
        return await self.page(
            stmt, sort=[LegalEntity.code, LegalEntity.id], cursor=cursor, limit=limit
        )

    async def by_ids(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, LegalEntity]:
        if not ids:
            return {}
        stmt = select(LegalEntity).where(LegalEntity.id.in_(ids))
        return {e.id: e for e in (await self.db.execute(stmt)).scalars()}

    async def party_ids(self) -> set[uuid.UUID]:
        """Parties that stand for one of our live entities: trading with them is inter-company."""
        stmt = select(LegalEntity.party_id).where(
            LegalEntity.archived_at.is_(None), LegalEntity.party_id.is_not(None)
        )
        return {p for p in (await self.db.execute(stmt)).scalars() if p is not None}

    async def registrations(self, entity_id: uuid.UUID) -> builtins.list[CompanyRegistration]:
        """The entity's own live registrations (not those of its locations)."""
        stmt = (
            select(CompanyRegistration)
            .where(
                CompanyRegistration.entity_id == entity_id,
                CompanyRegistration.location_id.is_(None),
                CompanyRegistration.archived_at.is_(None),
            )
            .order_by(CompanyRegistration.type_code, CompanyRegistration.id)
            .execution_options(**{ENTITY_SCOPE_OPTION: False})
        )
        return list((await self.db.execute(stmt)).scalars())

    async def counts(self, entity_id: uuid.UUID) -> tuple[int, int]:
        """Live locations and company bank accounts of the entity."""
        locations = select(func.count(Location.id)).where(
            Location.entity_id == entity_id, Location.archived_at.is_(None)
        )
        accounts = select(func.count(CompanyBankAccount.id)).where(
            CompanyBankAccount.entity_id == entity_id, CompanyBankAccount.archived_at.is_(None)
        )
        off = {ENTITY_SCOPE_OPTION: False}
        return (
            int((await self.db.execute(locations.execution_options(**off))).scalar_one()),
            int((await self.db.execute(accounts.execution_options(**off))).scalar_one()),
        )

    async def dependents(self, entity_id: uuid.UUID) -> builtins.list[Dependents]:
        """Open work of the entity (ADR 0074): what blocks archiving it."""
        checks: list[_Check] = [
            (
                SubjectType.SALES_ORDER,
                SalesOrder,
                SalesOrder.ref,
                (
                    SalesOrder.entity_id == entity_id,
                    SalesOrder.status.in_(_OPEN_SALES),
                    SalesOrder.archived_at.is_(None),
                ),
            ),
            (
                SubjectType.PURCHASE_ORDER,
                PurchaseOrder,
                PurchaseOrder.ref,
                (
                    PurchaseOrder.entity_id == entity_id,
                    PurchaseOrder.status.in_(_OPEN_PURCHASES),
                    PurchaseOrder.archived_at.is_(None),
                ),
            ),
            (
                SubjectType.INVOICE,
                Invoice,
                func.coalesce(Invoice.ref, ""),
                (Invoice.entity_id == entity_id, Invoice.status.in_(_OPEN_INVOICES)),
            ),
            (
                SubjectType.SHIPMENT,
                Shipment,
                Shipment.ref,
                (
                    Shipment.entity_id == entity_id,
                    Shipment.archived_at.is_(None),
                    Shipment.status.not_in([s.value for s in TERMINAL_STATUSES]),
                ),
            ),
        ]
        return await _dependents(self.db, checks)


class MembershipEntityRepository(BaseRepository[MembershipEntity]):
    model = MembershipEntity

    async def scope_of(
        self, membership_id: uuid.UUID
    ) -> tuple[builtins.list[uuid.UUID], builtins.list[uuid.UUID]]:
        """Every entity the member is limited to (archived ones too: archiving an entity must
        never widen a member's access) and the live ones, home entity first."""
        stmt = (
            select(MembershipEntity.entity_id, LegalEntity.archived_at)
            .join(LegalEntity, LegalEntity.id == MembershipEntity.entity_id)
            .where(MembershipEntity.membership_id == membership_id)
            .order_by(MembershipEntity.position, MembershipEntity.created_at)
        )
        rows = (await self.db.execute(stmt)).all()
        return [r[0] for r in rows], [r[0] for r in rows if r[1] is None]

    async def for_membership(self, membership_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """The member's entities, home entity first (empty: every entity)."""
        stmt = (
            select(MembershipEntity.entity_id)
            .join(LegalEntity, LegalEntity.id == MembershipEntity.entity_id)
            .where(
                MembershipEntity.membership_id == membership_id,
                LegalEntity.archived_at.is_(None),
            )
            .order_by(MembershipEntity.position, MembershipEntity.created_at)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace(
        self, tenant_id: uuid.UUID, membership_id: uuid.UUID, entity_ids: Sequence[uuid.UUID]
    ) -> None:
        await self.db.execute(
            delete(MembershipEntity).where(MembershipEntity.membership_id == membership_id)
        )
        for position, entity_id in enumerate(entity_ids):
            self.db.add(
                MembershipEntity(
                    tenant_id=tenant_id,
                    membership_id=membership_id,
                    entity_id=entity_id,
                    position=position,
                )
            )
        await self.db.flush()

    async def membership(self, membership_id: uuid.UUID) -> Membership | None:
        return await self.db.get(Membership, membership_id)


@dataclass(frozen=True)
class EntityTotals:
    """Open sales, purchases and receivables of one entity in one currency (group summary)."""

    entity_id: uuid.UUID
    measure: str
    currency: str
    external: Decimal
    intercompany: Decimal


class IntercompanyRepository(BaseRepository[IntercompanyLink]):
    model = IntercompanyLink

    async def by_sales_order(self, sales_order_id: uuid.UUID) -> IntercompanyLink | None:
        stmt = select(IntercompanyLink).where(IntercompanyLink.sales_order_id == sales_order_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        entity_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[IntercompanyLink], str | None]:
        stmt = select(IntercompanyLink)
        if entity_id is not None:
            stmt = stmt.where(
                or_(
                    IntercompanyLink.seller_entity_id == entity_id,
                    IntercompanyLink.buyer_entity_id == entity_id,
                )
            )
        return await self.page(
            stmt,
            sort=[IntercompanyLink.created_at, IntercompanyLink.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def orders(
        self, sales_order_ids: Sequence[uuid.UUID], purchase_order_ids: Sequence[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, SalesOrder], dict[uuid.UUID, PurchaseOrder]]:
        """The linked orders, whichever entity they belong to (the link names both)."""
        sales = {
            s.id: s
            for s in (
                await self.db.execute(
                    select(SalesOrder)
                    .where(SalesOrder.id.in_(sales_order_ids))
                    .execution_options(**{ENTITY_SCOPE_OPTION: False})
                )
            ).scalars()
        }
        purchases = {
            p.id: p
            for p in (
                await self.db.execute(
                    select(PurchaseOrder)
                    .where(PurchaseOrder.id.in_(purchase_order_ids))
                    .execution_options(**{ENTITY_SCOPE_OPTION: False})
                )
            ).scalars()
        }
        return sales, purchases

    async def totals(self, entity_party_ids: set[uuid.UUID]) -> builtins.list[EntityTotals]:
        """Per entity and currency: open sales orders, open purchase orders and receivables,
        split into external and inter-company (the counterparty is one of our entities)."""
        out: builtins.list[EntityTotals] = []
        parties = list(entity_party_ids) or [uuid.UUID(int=0)]
        measures = (
            (
                "open_sales_orders",
                SalesOrder.entity_id,
                SalesOrder.currency,
                SalesOrder.total_amount,
                SalesOrder.customer_id,
                (SalesOrder.status.in_(_OPEN_SALES), SalesOrder.archived_at.is_(None)),
            ),
            (
                "open_purchase_orders",
                PurchaseOrder.entity_id,
                PurchaseOrder.currency,
                PurchaseOrder.total_amount,
                PurchaseOrder.supplier_id,
                (PurchaseOrder.status.in_(_OPEN_PURCHASES), PurchaseOrder.archived_at.is_(None)),
            ),
            (
                "receivables",
                Invoice.entity_id,
                Invoice.currency,
                Invoice.outstanding_amount,
                Invoice.customer_id,
                (Invoice.status.in_(_OPEN_INVOICES),),
            ),
        )
        for measure, entity_col, currency_col, amount_col, party_col, where in measures:
            inter = party_col.in_(parties)
            stmt = (
                select(
                    entity_col,
                    currency_col,
                    func.coalesce(func.sum(amount_col).filter(~inter), 0),
                    func.coalesce(func.sum(amount_col).filter(inter), 0),
                )
                .where(*where, amount_col.is_not(None))
                .group_by(entity_col, currency_col)
            )
            for row in (await self.db.execute(stmt)).all():
                out.append(
                    EntityTotals(
                        row[0], measure, row[1], Decimal(str(row[2])), Decimal(str(row[3]))
                    )
                )
        return out


class LocationRepository(BaseRepository[Location]):
    model = Location

    async def get_live(self, location_id: uuid.UUID, *, lock: bool = False) -> Location | None:
        stmt = select(Location).where(Location.id == location_id, Location.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_code(self, code: str, *, exclude: uuid.UUID | None = None) -> Location | None:
        stmt = select(Location).where(
            Location.archived_at.is_(None), func.upper(Location.code) == code.upper()
        )
        if exclude is not None:
            stmt = stmt.where(Location.id != exclude)
        return (
            await self.db.execute(stmt.execution_options(**{ENTITY_SCOPE_OPTION: False}))
        ).scalar_one_or_none()

    async def search(
        self,
        *,
        entity_id: uuid.UUID | None,
        kind: str | None,
        country: str | None,
        q: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Location], str | None]:
        stmt = select(Location)
        if not include_archived:
            stmt = stmt.where(Location.archived_at.is_(None))
        if entity_id is not None:
            stmt = stmt.where(Location.entity_id == entity_id)
        if kind:
            stmt = stmt.where(Location.kind == kind)
        if country:
            stmt = stmt.where(Location.country == country)
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Location.name.ilike(pattern),
                    Location.code.ilike(pattern),
                    Location.city.ilike(pattern),
                )
            )
        return await self.page(stmt, sort=[Location.code, Location.id], cursor=cursor, limit=limit)

    async def registrations(self, location_id: uuid.UUID) -> builtins.list[CompanyRegistration]:
        stmt = (
            select(CompanyRegistration)
            .where(
                CompanyRegistration.location_id == location_id,
                CompanyRegistration.archived_at.is_(None),
            )
            .order_by(CompanyRegistration.type_code, CompanyRegistration.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def dependents(self, location_id: uuid.UUID) -> builtins.list[Dependents]:
        """Live registrations and open orders that use the location (ADR 0074)."""
        checks: list[_Check] = [
            (
                SubjectType.COMPANY_REGISTRATION,
                CompanyRegistration,
                CompanyRegistration.number,
                (
                    CompanyRegistration.location_id == location_id,
                    CompanyRegistration.archived_at.is_(None),
                ),
            ),
            (
                SubjectType.SALES_ORDER,
                SalesOrder,
                SalesOrder.ref,
                (
                    or_(
                        SalesOrder.ship_from_location_id == location_id,
                        SalesOrder.bill_from_location_id == location_id,
                    ),
                    SalesOrder.status.in_(_OPEN_SALES),
                    SalesOrder.archived_at.is_(None),
                ),
            ),
            (
                SubjectType.PURCHASE_ORDER,
                PurchaseOrder,
                PurchaseOrder.ref,
                (
                    PurchaseOrder.ship_to_location_id == location_id,
                    PurchaseOrder.status.in_(_OPEN_PURCHASES),
                    PurchaseOrder.archived_at.is_(None),
                ),
            ),
        ]
        return await _dependents(self.db, [(t, m, r, w) for t, m, r, w in checks])


class EntityLookupRepository:
    """Which entity a record belongs to (numbering per entity, inter-company)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def of_requirement(self, requirement_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(Requirement.entity_id, Requirement.id, requirement_id)

    async def of_quotation(self, quotation_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(Quotation.entity_id, Quotation.id, quotation_id)

    async def of_sales_order(self, sales_order_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(SalesOrder.entity_id, SalesOrder.id, sales_order_id)

    async def of_shipment(self, shipment_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(Shipment.entity_id, Shipment.id, shipment_id)

    async def of_bank_account(self, account_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(CompanyBankAccount.entity_id, CompanyBankAccount.id, account_id)

    async def of_payment(self, payment_id: uuid.UUID) -> uuid.UUID | None:
        return await self._entity(PaymentReceived.entity_id, PaymentReceived.id, payment_id)

    async def _entity(
        self,
        column: Any,
        id_column: Any,
        value: uuid.UUID,
    ) -> uuid.UUID | None:
        stmt = select(column).where(id_column == value)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def numbering_series(
        self, entity_id: uuid.UUID, key: str, *, lock: bool = False
    ) -> NumberingSeries | None:
        stmt = select(NumberingSeries).where(
            NumberingSeries.entity_id == entity_id, NumberingSeries.key == key
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


async def _dependents(
    db: AsyncSession,
    checks: Sequence[_Check],
) -> builtins.list[Dependents]:
    """Count per kind and the first few references (across entities: archiving is about every
    record, whoever may see it)."""
    out: builtins.list[Dependents] = []
    for subject_type, model, ref, where in checks:
        count_stmt = (
            select(func.count())
            .select_from(model)
            .where(*where)
            .execution_options(**{ENTITY_SCOPE_OPTION: False})
        )
        count = int((await db.execute(count_stmt)).scalar_one())
        if count == 0:
            continue
        refs_stmt = (
            select(ref)
            .where(*where)
            .order_by(ref)
            .limit(SAMPLE)
            .execution_options(**{ENTITY_SCOPE_OPTION: False})
        )
        refs = [str(r) for r in (await db.execute(refs_stmt)).scalars()]
        out.append(Dependents(subject_type, count, refs))
    return out
