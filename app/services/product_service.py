"""Product master data and dangerous-goods (IMDG) details."""

from __future__ import annotations

import uuid
from datetime import datetime

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.intake_constants import PRODUCT_INDEX_TIMER
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.product import Product, ProductDGInfo
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import DependentsRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.reliability import TimerRepository
from app.schemas.pagination import Page
from app.schemas.product import (
    DGInfoRead,
    DGInfoWrite,
    ProductCreate,
    ProductRead,
    ProductUpdate,
)
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "product"


class ProductService:
    def __init__(
        self,
        ctx: TenantContext,
        products: ProductRepository,
        dg: ProductDGRepository,
        audit: AuditRepository,
        events: EventRepository,
        timers: TimerRepository | None = None,
        dependents: DependentsRepository | None = None,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._products = products
        self._dg = dg
        self._audit = audit
        self._events = events
        self._timers = timers
        self._dependents = dependents
        self._permissions = permissions

    async def _schedule_index(self, product: Product) -> None:
        """Re-index the product's vector in the same transaction (outbox-style, ADR 0050): the
        timer is committed with the write and fired by the timer dispatcher; one per version."""
        if self._timers is None:
            return
        await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=PRODUCT_INDEX_TIMER,
            subject_type=SUBJECT,
            subject_id=product.id,
            due_at=clock.now(),
            dedupe_key=f"{PRODUCT_INDEX_TIMER}:{product.id}:v{product.version}",
        )

    async def list(
        self,
        *,
        category: str | None = None,
        is_dg: bool | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ProductRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._products.search(
            category=category,
            is_dg=is_dg,
            q=q,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[ProductRead.model_validate(p) for p in rows], next_cursor=next_cursor)

    async def get(self, product_id: uuid.UUID) -> ProductRead:
        """Archived products stay readable (orders and shipments that used them link here)."""
        product = await self._products.get(product_id)
        if product is None:
            raise NotFoundError("Product not found.", context={"product_id": str(product_id)})
        return ProductRead.model_validate(product)

    async def create(self, data: ProductCreate) -> ProductRead:
        await self._ensure_sku_free(data.sku)
        product = await self._products.add(
            Product(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{**data.model_dump(mode="json"), "net_weight_per_unit": data.net_weight_per_unit},
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=f"Added product {product.sku}",
            changes=changes_between(
                {},
                ProductRead.model_validate(product).model_dump(mode="json"),
                fields=data.model_fields_set | {"sku", "name"},
            ),
        )
        await self._schedule_index(product)
        await self._events.append(
            self._ctx,
            type="product.created",
            subject_type=SUBJECT,
            subject_id=product.id,
            payload={"sku": product.sku, "name": product.name},
        )
        return ProductRead.model_validate(product)

    async def update(
        self, product_id: uuid.UUID, data: ProductUpdate, *, expected_version: int
    ) -> ProductRead:
        product = await self._require(product_id, lock=True, write=True)
        ensure_version(expected_version, product.version)
        changes = data.model_dump(mode="json", exclude_unset=True)
        if "sku" in changes and changes["sku"] != product.sku:
            await self._ensure_sku_free(changes["sku"])
        if "net_weight_per_unit" in changes:
            changes["net_weight_per_unit"] = data.net_weight_per_unit
        before = ProductRead.model_validate(product).model_dump(mode="json")
        for field, value in changes.items():
            setattr(product, field, value)
        if changes.get("is_dg") is False:
            existing = await self._dg.for_product(product.id)
            if existing is not None:
                await self._dg.delete(existing)
        product.version += 1
        product.updated_by = self._ctx.actor_id
        await self._products.flush()
        await self._products.refresh(product)
        read = ProductRead.model_validate(product)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=product.id,
                summary=f"Updated product {product.sku}",
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="product.updated",
                subject_type=SUBJECT,
                subject_id=product.id,
                payload={"fields": sorted(diff)},
            )
            await self._schedule_index(product)
        return read

    async def delete(self, product_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074): 409 with the open orders and shipments that still use it."""
        product = await self._require(product_id, lock=True, write=True)
        ensure_version(expected_version, product.version)
        if self._dependents is not None:
            ensure_no_dependents(await self._dependents.of_product(product.id))
        await self._set_archived(product, clock.now())

    async def restore(self, product_id: uuid.UUID) -> ProductRead:
        ensure_can_see_archived(self._permissions, True)
        product = await self._products.get_for_update(product_id)
        if product is None:
            raise NotFoundError("Product not found.", context={"product_id": str(product_id)})
        if product.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        if await self._products.get_by_sku(product.sku) is not None:
            raise ConflictError(copy.ARCHIVE["sku_taken"], details={"sku": product.sku})
        await self._set_archived(product, None)
        return ProductRead.model_validate(product)

    async def _set_archived(self, product: Product, at: datetime | None) -> None:
        before = jsonable(product.archived_at)
        product.archived_at = at
        product.version += 1
        product.updated_by = self._ctx.actor_id
        await self._products.flush()
        await self._products.refresh(product)
        archived = at is not None
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=f"{'Archived' if archived else 'Restored'} product {product.sku}",
            changes={"archived_at": {"from": before, "to": jsonable(at)}},
        )
        await self._events.append(
            self._ctx,
            type="product.archived" if archived else "product.restored",
            subject_type=SUBJECT,
            subject_id=product.id,
            payload={"sku": product.sku, "name": product.name},
        )
        await self._schedule_index(product)

    async def get_dg(self, product_id: uuid.UUID) -> DGInfoRead:
        await self._require(product_id)
        dg = await self._dg.for_product(product_id)
        if dg is None:
            raise NotFoundError("No dangerous-goods details for this product.")
        return DGInfoRead.model_validate(dg)

    async def put_dg(self, product_id: uuid.UUID, data: DGInfoWrite) -> DGInfoRead:
        product = await self._require(product_id, lock=True, write=True)
        values = {**data.model_dump(mode="json"), "flash_point_c": data.flash_point_c}
        dg = await self._dg.for_product(product_id)
        if dg is None:
            dg = await self._dg.add(
                ProductDGInfo(tenant_id=self._ctx.tenant_id, product_id=product_id, **values)
            )
        else:
            for field, value in values.items():
                setattr(dg, field, value)
        if not product.is_dg:
            product.is_dg = True
            product.version += 1
        await self._products.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=product_id,
            summary=f"Dangerous-goods details set: UN{data.un_number} class {data.imdg_class}",
        )
        return DGInfoRead.model_validate(dg)

    async def _require(
        self, product_id: uuid.UUID, *, lock: bool = False, write: bool = False
    ) -> Product:
        """The product (archived ones too: they stay readable); for a write, 409 when archived
        (restore it first, ADR 0074 §4)."""
        product = await (
            self._products.get_for_update(product_id) if lock else self._products.get(product_id)
        )
        if product is None:
            raise NotFoundError("Product not found.", context={"product_id": str(product_id)})
        if write:
            ensure_not_archived(product.archived_at)
        return product

    async def _ensure_sku_free(self, sku: str) -> None:
        if await self._products.get_by_sku(sku) is not None:
            raise ConflictError(f"A product with SKU {sku} already exists.", details={"sku": sku})
