"""Approved suppliers of a product (PRD-03g; ADR 0134).

One live row per product and supplier (a party with the supplier role): their code and name for
the product, the last price we paid, lead time, minimum order quantity, approval status and date,
and at most one preferred supplier (approved or conditional only).

The last price is a cost (ADR 0025): roles that may not see costs get `null` with
`costs_visible: false` and can't set it (403). A purchase order (issued, not cancelled) newer than
the stored price wins, so the list always shows the newest price we agreed. Units are UN/ECE Rec 20
codes that convert to the product's unit (ADR 0082).
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.quality_constants import USABLE_SUPPLIER_STATUSES, SupplierApproval
from app.models.product import Product
from app.models.quality import ProductSupplier
from app.repositories.product_catalog import CatalogReferenceRepository, ProductUnitRepository
from app.repositories.quality import PartyRef, PurchasePrice, QualityRepositories
from app.schemas.quality import SupplierCreate, SupplierPage, SupplierRead, SupplierUpdate
from app.services.product_catalog_service import converter_for, unit_facts
from app.services.product_records import ProductRecords
from app.services.product_units import with_custom_units
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

_PRICE_FIELDS = ("last_price", "last_price_currency", "last_price_unit", "last_price_on")
_FIELDS = (
    "supplier_product_code",
    "supplier_product_name",
    *_PRICE_FIELDS,
    "lead_time_days",
    "moq",
    "moq_unit",
    "approval_status",
    "approved_on",
    "preferred",
    "notes",
)


class ProductSupplierService:
    def __init__(
        self,
        records: ProductRecords,
        repos: QualityRepositories,
        units: ProductUnitRepository,
        reference: CatalogReferenceRepository,
        *,
        costs_visible: bool,
        permissions: frozenset[Permission] = frozenset(),
        suppliers_visible: bool = True,
    ) -> None:
        self._p = records
        # Every row names a supplier: a role that hides suppliers gets none of it (ADR 0145).
        self._suppliers_visible = suppliers_visible
        self._r = repos
        self._units = units
        self._reference = reference
        self._ctx = records.ctx
        self._costs_visible = costs_visible
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        product_id: uuid.UUID,
        *,
        approval_status: SupplierApproval | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> SupplierPage:
        self._ensure_suppliers_visible()
        ensure_can_see_archived(self._permissions, include_archived)
        await self._p.product(product_id)
        rows, next_cursor = await self._r.suppliers.search(
            product_id,
            approval_status=approval_status.value if approval_status else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return SupplierPage(items=await self._reads(product_id, rows), next_cursor=next_cursor)

    async def get(self, product_id: uuid.UUID, row_id: uuid.UUID) -> SupplierRead:
        self._ensure_suppliers_visible()
        await self._p.product(product_id)
        row = await self._row(product_id, row_id)
        return (await self._reads(product_id, [row]))[0]

    # ---------------------------------------------------------------- writes

    async def create(self, product_id: uuid.UUID, data: SupplierCreate) -> SupplierRead:
        self._ensure_suppliers_visible()
        product = await self._p.product(product_id, lock=True, write=True)
        sent = data.model_dump(exclude_unset=True)
        self._ensure_cost_access(sent)
        party = await self._supplier(data.supplier_id)
        if await self._r.suppliers.live_for(product.id, party.id) is not None:
            raise ConflictError(
                copy.QUALITY["supplier_exists"], details={"code": "supplier_exists"}
            )
        values = data.model_dump(exclude={"supplier_id"})
        values = await self._checked(product, values, previous_status=None)
        if values["preferred"]:
            await self._r.suppliers.clear_preferred(product.id, keep=None)
        row = await self._r.suppliers.add(
            ProductSupplier(
                tenant_id=self._ctx.tenant_id,
                product_id=product.id,
                supplier_id=party.id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._r.suppliers.refresh(row)
        await self._p.record(
            product,
            action=AuditAction.CREATE,
            summary=copy.QUALITY["supplier_added"].format(supplier=party.name, sku=product.sku),
            changes={
                f"supplier.{row.id}.{k}": v
                for k, v in changes_between(
                    {}, {"supplier_id": str(party.id), **_audit_view(row)}
                ).items()
            },
            event="product.supplier_added",
            # Events reach the activity feed: never a cost (ADR 0025).
            payload={"product_supplier_id": str(row.id), "supplier_id": str(party.id)},
        )
        return (await self._reads(product.id, [row]))[0]

    async def update(
        self,
        product_id: uuid.UUID,
        row_id: uuid.UUID,
        data: SupplierUpdate,
        *,
        expected_version: int,
    ) -> SupplierRead:
        self._ensure_suppliers_visible()
        product = await self._p.product(product_id, lock=True, write=True)
        row = await self._row(product_id, row_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        sent = data.model_dump(exclude_unset=True)
        self._ensure_cost_access(sent)
        for field in ("approval_status", "preferred"):
            if field in sent and sent[field] is None:
                sent.pop(field)
        current = {f: getattr(row, f) for f in _FIELDS}
        merged = {**current, **sent}
        if any(f in sent for f in _PRICE_FIELDS) and sent.get("last_price", 1) is None:
            # Clearing the price clears its currency, unit and date with it.
            for f in _PRICE_FIELDS:
                merged[f] = None
        if "moq" in sent and sent["moq"] is None:
            merged["moq_unit"] = None
        values = await self._checked(
            product, merged, previous_status=SupplierApproval(row.approval_status)
        )
        before = _audit_view(row)
        for field, value in values.items():
            setattr(row, field, value)
        if row.preferred:
            await self._r.suppliers.clear_preferred(product.id, keep=row.id)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.suppliers.flush()
        await self._r.suppliers.refresh(row)
        diff = changes_between(before, _audit_view(row))
        if diff:
            parties = await self._r.lookups.parties([row.supplier_id])
            name = parties[row.supplier_id].name if row.supplier_id in parties else ""
            await self._p.record(
                product,
                summary=copy.QUALITY["supplier_updated"].format(supplier=name, sku=product.sku),
                changes={f"supplier.{row.id}.{k}": v for k, v in diff.items()},
                event="product.supplier_updated",
                payload={"product_supplier_id": str(row.id), "fields": sorted(diff)},
            )
        return (await self._reads(product.id, [row]))[0]

    async def archive(
        self, product_id: uuid.UUID, row_id: uuid.UUID, *, expected_version: int
    ) -> None:
        self._ensure_suppliers_visible()
        product = await self._p.product(product_id, lock=True, write=True)
        row = await self._row(product_id, row_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        at = clock.now()
        changes: dict[str, Any] = {
            f"supplier.{row.id}.archived_at": {"from": None, "to": jsonable(at)}
        }
        if row.preferred:
            changes[f"supplier.{row.id}.preferred"] = {"from": True, "to": False}
        row.archived_at = at
        row.preferred = False
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.suppliers.flush()
        parties = await self._r.lookups.parties([row.supplier_id])
        name = parties[row.supplier_id].name if row.supplier_id in parties else ""
        await self._p.record(
            product,
            action=AuditAction.ARCHIVE,
            summary=copy.QUALITY["supplier_archived"].format(supplier=name, sku=product.sku),
            changes=changes,
            event="product.supplier_archived",
            payload={"product_supplier_id": str(row.id), "supplier_id": str(row.supplier_id)},
        )

    # ---------------------------------------------------------------- rules

    def _ensure_suppliers_visible(self) -> None:
        if not self._suppliers_visible:
            raise PermissionDeniedError(
                copy.COMPOSE["costs_hidden"], details={"code": "costs_hidden"}
            )

    def _ensure_cost_access(self, sent: dict[str, Any]) -> None:
        if not self._costs_visible and any(f in sent for f in _PRICE_FIELDS):
            raise PermissionDeniedError(copy.COMPOSE["costs_hidden"])

    async def _supplier(self, party_id: uuid.UUID) -> PartyRef:
        party = (await self._r.lookups.parties([party_id])).get(party_id)
        if party is None or party.archived:
            raise UnprocessableError(
                copy.QUALITY["supplier_party_not_found"], details={"code": "supplier_not_found"}
            )
        if PartyRole.SUPPLIER.value not in party.roles:
            raise UnprocessableError(
                copy.QUALITY["supplier_role"], details={"code": "supplier_role"}
            )
        return party

    async def _checked(
        self,
        product: Product,
        values: dict[str, Any],
        *,
        previous_status: SupplierApproval | None,
    ) -> dict[str, Any]:
        out = {f: values.get(f) for f in _FIELDS}
        if out["last_price"] is not None:
            if out["last_price_currency"] is None:
                raise UnprocessableError(
                    copy.QUALITY["supplier_price_currency"], details={"code": "price_currency"}
                )
            out["last_price_unit"] = out["last_price_unit"] or product.unit
            out["last_price_on"] = out["last_price_on"] or clock.now().date()
        elif out["last_price_currency"] is not None or out["last_price_unit"] is not None:
            raise UnprocessableError(
                copy.QUALITY["supplier_price_currency"], details={"code": "price_currency"}
            )
        if out["moq"] is not None and out["moq_unit"] is None:
            out["moq_unit"] = product.unit
        elif out["moq"] is None and out["moq_unit"] is not None:
            raise UnprocessableError(
                copy.QUALITY["supplier_moq_unit"], details={"code": "moq_unit"}
            )
        await self._check_units(product, [out["last_price_unit"], out["moq_unit"]])
        status = SupplierApproval(out["approval_status"] or SupplierApproval.PENDING)
        out["approval_status"] = status.value
        if status in USABLE_SUPPLIER_STATUSES:
            if previous_status not in USABLE_SUPPLIER_STATUSES:
                # Approved now: by this person, on the date given or today.
                out["approved_on"] = out["approved_on"] or clock.now().date()
                out["approved_by"] = self._ctx.actor_id
            elif out["approved_on"] is None:
                out["approved_on"] = clock.now().date()
        if out["preferred"] is None:
            out["preferred"] = False
        if out["preferred"] and status not in USABLE_SUPPLIER_STATUSES:
            if previous_status in USABLE_SUPPLIER_STATUSES:
                # Suspended or rejected now: no longer the preferred supplier.
                out["preferred"] = False
            else:
                raise ConflictError(
                    copy.QUALITY["supplier_not_approved"],
                    details={"code": "supplier_not_approved"},
                )
        return out

    async def _check_units(self, product: Product, units: builtins.list[str | None]) -> None:
        wanted = [u for u in units if u is not None and u != product.unit]
        if not wanted:
            return
        converter = converter_for(
            product,
            await self._units.for_product(product.id),
            with_custom_units(
                unit_facts(await self._reference.units()), await self._reference.custom_units()
            ),
        )
        for unit in wanted:
            if converter.factor(unit) is None:
                raise UnprocessableError(
                    copy.QUALITY["supplier_unit_not_convertible"].format(
                        unit=unit, base=product.unit
                    ),
                    details={"code": "unit_not_convertible", "unit": unit},
                )

    # ---------------------------------------------------------------- reads

    async def _row(
        self, product_id: uuid.UUID, row_id: uuid.UUID, *, lock: bool = False
    ) -> ProductSupplier:
        row = await self._r.suppliers.get_for_product(product_id, row_id, lock=lock)
        if row is None:
            raise NotFoundError(
                copy.QUALITY["supplier_not_found"], context={"product_supplier_id": str(row_id)}
            )
        return row

    async def _reads(
        self, product_id: uuid.UUID, rows: builtins.list[ProductSupplier]
    ) -> builtins.list[SupplierRead]:
        suppliers = [r.supplier_id for r in rows]
        parties = await self._r.lookups.parties(suppliers)
        prices = (
            await self._r.suppliers.purchase_prices(product_id, suppliers)
            if self._costs_visible
            else {}
        )
        return [self._read(r, parties.get(r.supplier_id), prices.get(r.supplier_id)) for r in rows]

    def _read(
        self, row: ProductSupplier, party: PartyRef | None, po: PurchasePrice | None
    ) -> SupplierRead:
        price: dict[str, Any] = {
            "last_price": None,
            "last_price_currency": None,
            "last_price_unit": None,
            "last_price_on": None,
            "last_price_source": None,
            "last_purchase_order_id": None,
            "last_purchase_order_ref": None,
        }
        if self._costs_visible:
            stored_on = row.last_price_on
            if po is not None and (
                row.last_price is None or stored_on is None or po.on > stored_on
            ):
                price.update(
                    last_price=po.unit_price,
                    last_price_currency=po.currency,
                    last_price_unit=po.unit,
                    last_price_on=po.on,
                    last_price_source="purchase_order",
                    last_purchase_order_id=po.purchase_order_id,
                    last_purchase_order_ref=po.purchase_order_ref,
                )
            elif row.last_price is not None:
                price.update(
                    last_price=row.last_price,
                    last_price_currency=row.last_price_currency,
                    last_price_unit=row.last_price_unit,
                    last_price_on=row.last_price_on,
                    last_price_source="manual",
                )
        return SupplierRead(
            id=row.id,
            product_id=row.product_id,
            supplier_id=row.supplier_id,
            supplier_name=party.name if party else "",
            supplier_archived=party.archived if party else False,
            supplier_product_code=row.supplier_product_code,
            supplier_product_name=row.supplier_product_name,
            costs_visible=self._costs_visible,
            lead_time_days=row.lead_time_days,
            moq=row.moq,
            moq_unit=row.moq_unit,
            approval_status=SupplierApproval(row.approval_status),
            approval_label=copy.SUPPLIER_APPROVAL_LABELS[row.approval_status],
            approved_on=row.approved_on,
            approved_by=row.approved_by,
            preferred=row.preferred,
            notes=row.notes,
            version=row.version,
            archived_at=row.archived_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
            **price,
        )


def _audit_view(row: ProductSupplier) -> dict[str, Any]:
    return {f: jsonable(getattr(row, f)) for f in (*_FIELDS, "approved_by")}
