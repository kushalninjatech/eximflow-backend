"""What the product's sub-records (specifications, certificates, suppliers) share (ADRs 0133,
0134): the product looked up in this workspace (404), refused while archived (409), and every
write audited on the product with field-level changes plus a `product.*` event.

Order of answers on a write: role (403, router), the product (404), archived (409), the
sub-record (404), its archive state (409), then its version (412/428) (ADR 0074 amendment 1).
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core import copy
from app.core.constants import AuditAction
from app.core.exceptions import NotFoundError
from app.core.tenancy import TenantContext
from app.models.product import Product
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.product import ProductRepository
from app.services.subject_access import ensure_not_archived

SUBJECT = "product"


class ProductRecords:
    def __init__(
        self,
        ctx: TenantContext,
        products: ProductRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self.ctx = ctx
        self.products = products
        self.audit = audit
        self.events = events

    async def product(
        self, product_id: uuid.UUID, *, lock: bool = False, write: bool = False
    ) -> Product:
        product = await (
            self.products.get_for_update(product_id) if lock else self.products.get(product_id)
        )
        if product is None:
            raise NotFoundError(
                copy.PRODUCT_CATALOG["product_not_found"], context={"product_id": str(product_id)}
            )
        if write:
            ensure_not_archived(product.archived_at)
        return product

    async def record(
        self,
        product: Product,
        *,
        summary: str,
        changes: dict[str, Any] | None,
        event: str,
        payload: dict[str, Any],
        action: AuditAction = AuditAction.UPDATE,
    ) -> None:
        await self.audit.record(
            self.ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=summary[:500],
            changes=changes or None,
        )
        await self.events.append(
            self.ctx, type=event, subject_type=SUBJECT, subject_id=product.id, payload=payload
        )
