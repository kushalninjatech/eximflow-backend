"""Product master data and dangerous-goods (IMDG) details."""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, ProductCategory
from app.core.diff import changes_between
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.intake_constants import PRODUCT_INDEX_TIMER
from app.core.permissions import Permission
from app.core.pricing_constants import ProductGroupBy
from app.core.tenancy import TenantContext
from app.models.product import Product, ProductDGInfo
from app.models.product_catalog import ProductClassification, ProductPacking, ProductUnit
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import DependentsRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.reliability import TimerRepository
from app.schemas.pagination import Page
from app.schemas.product import (
    DGInfoRead,
    DGInfoWrite,
    ProductBoard,
    ProductCreate,
    ProductDetail,
    ProductDuplicate,
    ProductGroup,
    ProductImageRead,
    ProductRead,
    ProductUpdate,
)
from app.services.product_catalog_service import CatalogRepositories
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "product"
BOARD_PER_GROUP = 20
# Copied by `duplicate`; everything else (SKU, name, lineage) is the variant's own.
_COPIED_FIELDS = (
    "description",
    "category",
    "hs_code",
    "hs_country",
    "unit",
    "default_packing",
    "net_weight_per_unit",
    "weight_unit",
    "origin_country",
    "is_dg",
    "attributes",
    "customs_description",
    "technical_name",
    "cas_number",
    "grade",
)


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
        catalog: CatalogRepositories | None = None,
    ) -> None:
        self._ctx = ctx
        self._products = products
        self._catalog = catalog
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
        hs_chapter: str | None = None,
        origin_country: str | None = None,
    ) -> Page[ProductRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._products.search(
            category=category,
            is_dg=is_dg,
            q=q,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
            hs_chapter=hs_chapter,
            origin_country=origin_country,
        )
        return Page(items=[ProductRead.model_validate(p) for p in rows], next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: ProductGroupBy,
        category: str | None = None,
        is_dg: bool | None = None,
        q: str | None = None,
        include_archived: bool = False,
        hs_chapter: str | None = None,
        origin_country: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> ProductBoard:
        """PRD-01 as a board: groups with their count and first products by name; a group's
        `next_cursor` continues on the plain list with that group's filter."""
        ensure_can_see_archived(self._permissions, include_archived)
        where = self._products.filters(
            category=category,
            is_dg=is_dg,
            q=q,
            include_archived=include_archived,
            hs_chapter=hs_chapter,
            origin_country=origin_country,
        )
        counts = dict(await self._products.group_counts(group_by.value, where))
        heads = await self._products.group_heads(group_by.value, per_group, where)
        items: dict[str, builtins.list[ProductRead]] = {}
        for key, product in heads:
            items.setdefault(key, []).append(ProductRead.model_validate(product))
        keys = builtins.list(counts)
        if show_empty:
            every = {
                ProductGroupBy.CATEGORY: [c.value for c in ProductCategory],
                ProductGroupBy.DG: ["dg", "not_dg"],
            }.get(group_by, [])
            keys += [k for k in every if k not in counts]
        groups = []
        for key in keys:
            rows = items.get(key, [])
            more = len(rows) > per_group
            groups.append(
                ProductGroup(
                    key=key,
                    label=_group_label(group_by, key),
                    count=counts.get(key, 0),
                    items=rows[:per_group],
                    next_cursor=_cursor_after(rows[per_group - 1]) if more else None,
                )
            )
        return ProductBoard(group_by=group_by, groups=groups)

    async def get(self, product_id: uuid.UUID) -> ProductDetail:
        """Archived products stay readable (orders and shipments that used them link here)."""
        product = await self._products.get(product_id)
        if product is None:
            raise NotFoundError("Product not found.", context={"product_id": str(product_id)})
        images = await self._products.images(product_id)
        return ProductDetail.model_validate(
            {
                **ProductRead.model_validate(product).model_dump(),
                "images": [
                    ProductImageRead(
                        file_link_id=i.link_id,
                        document_id=i.document_id,
                        original_filename=i.original_filename,
                        mime_type=i.mime_type,
                        size_bytes=i.size_bytes,
                        label=i.label,
                        linked_at=i.linked_at,
                    )
                    for i in images
                ],
            }
        )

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

    async def duplicate(self, product_id: uuid.UUID, data: ProductDuplicate) -> ProductRead:
        """Duplicate as a variant (PRD-03): a new product with a new SKU, the same master data,
        DG details, tariff codes, unit conversions and live packings, and `variant_of_id` pointing
        at the original. Files, notes and price-list lines stay with the original. An archived
        product can be duplicated (to revive a range under a new SKU)."""
        source = await self._require(product_id)
        await self._ensure_sku_free(data.sku)
        values: dict[str, Any] = {f: getattr(source, f) for f in _COPIED_FIELDS}
        values["attributes"] = dict(source.attributes or {})
        product = await self._products.add(
            Product(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                sku=data.sku,
                name=data.name or source.name,
                variant_of_id=source.id,
                **values,
            )
        )
        copied = await self._copy_details(source, product)
        read = ProductRead.model_validate(product)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=f"Added product {product.sku} as a variant of {source.sku}",
            changes=changes_between(
                {},
                read.model_dump(mode="json"),
                fields={"sku", "name", "variant_of_id", *_COPIED_FIELDS},
            ),
        )
        await self._schedule_index(product)
        await self._events.append(
            self._ctx,
            type="product.created",
            subject_type=SUBJECT,
            subject_id=product.id,
            payload={
                "sku": product.sku,
                "name": product.name,
                "variant_of": str(source.id),
                "copied": copied,
            },
        )
        return read

    async def _copy_details(self, source: Product, target: Product) -> dict[str, int]:
        """DG details, classifications, unit conversions and live packings onto the variant."""
        copied = {"dangerous_goods": 0, "classifications": 0, "units": 0, "packings": 0}
        dg = await self._dg.for_product(source.id)
        if dg is not None:
            await self._dg.add(
                ProductDGInfo(
                    tenant_id=self._ctx.tenant_id,
                    product_id=target.id,
                    **{c: getattr(dg, c) for c in _DG_FIELDS},
                )
            )
            copied["dangerous_goods"] = 1
        if self._catalog is None:
            return copied
        audit = {"created_by": self._ctx.actor_id, "updated_by": self._ctx.actor_id}
        for row in await self._catalog.classifications.for_product(source.id):
            await self._catalog.classifications.add(
                ProductClassification(
                    tenant_id=self._ctx.tenant_id,
                    product_id=target.id,
                    country=row.country,
                    export_code=row.export_code,
                    import_code=row.import_code,
                    notes=row.notes,
                    **audit,
                )
            )
            copied["classifications"] += 1
        units = await self._catalog.units.for_product(source.id)
        await self._catalog.units.replace(
            target.id,
            [
                ProductUnit(
                    tenant_id=self._ctx.tenant_id,
                    product_id=target.id,
                    unit=u.unit,
                    factor=u.factor,
                    position=u.position,
                    **audit,
                )
                for u in units
            ],
        )
        copied["units"] = len(units)
        for p in await self._catalog.packings.for_product(source.id):
            await self._catalog.packings.add(
                ProductPacking(
                    tenant_id=self._ctx.tenant_id,
                    product_id=target.id,
                    **{c: getattr(p, c) for c in _PACKING_COLUMNS},
                    container_fill=[dict(c) for c in p.container_fill],
                    **audit,
                )
            )
            copied["packings"] += 1
        return copied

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


_DG_FIELDS = (
    "un_number",
    "proper_shipping_name",
    "imdg_class",
    "subsidiary_risks",
    "packing_group",
    "marine_pollutant",
    "flash_point_c",
    "ems",
)
_PACKING_COLUMNS = (
    "name",
    "package_type",
    "quantity_per_package",
    "quantity_unit",
    "inner_package_type",
    "inner_count",
    "net_weight",
    "tare_weight",
    "gross_weight",
    "weight_unit",
    "length",
    "width",
    "height",
    "dimension_unit",
    "volume_cbm",
    "packages_per_pallet",
    "is_default",
    "notes",
)


def _group_label(group: ProductGroupBy, key: str) -> str:
    if key in copy.PRODUCT_GROUP_LABELS:
        return copy.PRODUCT_GROUP_LABELS[key]
    if group is ProductGroupBy.ORIGIN_COUNTRY:
        from app.services.compose.formatting import country_name

        return country_name(key)
    if group is ProductGroupBy.HS_CHAPTER:
        return f"Chapter {key}"
    return key.replace("_", " ").capitalize()


def _cursor_after(product: ProductRead) -> str:
    """The list endpoint's cursor after this product (sort: name, id)."""
    from app.core.pagination import encode_cursor

    return encode_cursor((product.name, product.id))
