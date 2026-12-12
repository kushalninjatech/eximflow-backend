"""Bills of materials (ADR 0730): revisions per save, component rules, retire.

`PUT` replaces the whole BOM: revision n+1 becomes `active`, revision n `superseded`. Nothing is
edited in place. Components must be live products of the workspace, never the product itself nor
a product whose active BOM reaches it at any depth (`find_cycle`), and the line's unit must
convert to the component's own unit (ADR 0082). The ETag is the active revision number.
"""

from __future__ import annotations

import builtins
import uuid
from collections import deque
from collections.abc import Iterable, Sequence
from typing import Any

from app.core import clock, copy
from app.core.bom_constants import BOM_RETIRED_EVENT, BOM_REVISED_EVENT, BomStatus
from app.core.constants import AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.http import ensure_version, parse_if_match
from app.core.tenancy import TenantContext
from app.models.bom import ProductBom, ProductBomLine
from app.models.product import Product
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bom import BomRepository, BomWithLines, ComponentFacts, RevisionTakenError
from app.repositories.product import ProductRepository
from app.schemas.bom import BomLineRead, BomRead, BomRevisionList, BomWrite
from app.services.product_units import UnitConverter, UnitFacts, with_custom_units

SUBJECT = "product"


def find_cycle(
    edges: Iterable[tuple[uuid.UUID, uuid.UUID]],
    product_id: uuid.UUID,
    component_ids: Sequence[uuid.UUID],
) -> builtins.list[uuid.UUID] | None:
    """The path from a component back to `product_id` through active BOM lines, if any.

    `edges` are (product, component) pairs of active BOMs; the product's own edges are ignored
    (its BOM is the one being replaced). A component equal to the product is the path `[product]`.
    The path starts at the component and ends at the product. Breadth-first, so it is a shortest
    one; components are tried in the order given.
    """
    children: dict[uuid.UUID, builtins.list[uuid.UUID]] = {}
    for parent, child in edges:
        if parent != product_id:
            children.setdefault(parent, []).append(child)
    for start in component_ids:
        if start == product_id:
            return [product_id]
        came_from: dict[uuid.UUID, uuid.UUID | None] = {start: None}
        queue: deque[uuid.UUID] = deque([start])
        while queue:
            node = queue.popleft()
            for child in children.get(node, ()):
                if child in came_from:
                    continue
                came_from[child] = node
                if child == product_id:
                    path: builtins.list[uuid.UUID] = [child]
                    back = came_from[child]
                    while back is not None:
                        path.append(back)
                        back = came_from[back]
                    return path[::-1]
                queue.append(child)
    return None


class BomService:
    def __init__(
        self,
        ctx: TenantContext,
        boms: BomRepository,
        products: ProductRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._boms = boms
        self._products = products
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------ reads

    async def get(self, product_id: uuid.UUID) -> BomRead:
        """The active revision (archived products stay readable)."""
        await self._product(product_id)
        bom = await self._boms.active(product_id)
        if bom is None:
            raise _bom_not_found(product_id)
        return (await self._read([await self._boms.with_lines(bom)]))[0]

    async def revisions(self, product_id: uuid.UUID) -> BomRevisionList:
        await self._product(product_id)
        return BomRevisionList(items=await self._read(await self._boms.revisions(product_id)))

    # ------------------------------------------------------------ writes

    async def replace(self, product_id: uuid.UUID, data: BomWrite, if_match: str | None) -> BomRead:
        """Save the whole BOM as a new active revision; the previous one is superseded."""
        # One BOM save per workspace at a time: the cycle walk below reads every active BOM. Taken
        # before any row lock: the new lines' foreign keys share-lock their component products,
        # so holding a product row while waiting here deadlocks against a crossing save.
        await self._boms.lock_writes(self._ctx.tenant_id)
        product = await self._product(product_id, write=True)
        previous = await self._boms.active(product_id, lock=True)
        if previous is not None:
            ensure_version(parse_if_match(if_match), previous.revision)
        elif if_match is not None and if_match.strip():
            # The client saw a revision that is no longer active (retired meanwhile).
            parse_if_match(if_match)
            raise PreconditionFailedError(
                copy.BOM["stale_no_active"], details={"current_version": None}
            )
        await self._check_lines(product, data)

        now = clock.now()
        if previous is not None:
            previous.status = BomStatus.SUPERSEDED.value
            previous.ended_at = now
            previous.updated_by = self._ctx.actor_id
            await self._boms.flush()
        number = await self._boms.next_revision(product_id)
        bom = ProductBom(
            tenant_id=self._ctx.tenant_id,
            product_id=product_id,
            revision=number,
            status=BomStatus.ACTIVE.value,
            note=data.note or None,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        lines = [
            ProductBomLine(
                tenant_id=self._ctx.tenant_id,
                line_no=i,
                component_product_id=line.component_product_id,
                quantity=line.quantity,
                unit=line.unit,
                scrap_pct=line.scrap_pct,
                note=line.note or None,
            )
            for i, line in enumerate(data.lines, start=1)
        ]
        try:
            saved = await self._boms.add_with_lines(bom, lines)
        except RevisionTakenError as exc:  # a concurrent save took this revision number
            raise PreconditionFailedError(
                copy.BOM["concurrent_save"], details={"current_version": None}
            ) from exc
        await self._boms.refresh(bom)

        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=product_id,
            summary=copy.BOM["audit_revised"].format(revision=number, sku=product.sku),
            changes={
                "bom_revision": {
                    "from": previous.revision if previous is not None else None,
                    "to": number,
                },
                "bom_lines": {"from": None, "to": len(lines)},
            },
        )
        await self._events.append(
            self._ctx,
            type=BOM_REVISED_EVENT,
            subject_type=SUBJECT,
            subject_id=product_id,
            payload={
                "product_id": str(product_id),
                "bom_id": str(bom.id),
                "revision": number,
                "previous_bom_id": str(previous.id) if previous is not None else None,
            },
        )
        return (await self._read([saved]))[0]

    async def retire(self, product_id: uuid.UUID, if_match: str | None) -> None:
        """Retire the active revision: the product has no BOM until the next save."""
        product = await self._product(product_id, write=True)
        bom = await self._boms.active(product_id, lock=True)
        if bom is None:
            raise _bom_not_found(product_id)
        ensure_version(parse_if_match(if_match), bom.revision)
        bom.status = BomStatus.RETIRED.value
        bom.ended_at = clock.now()
        bom.updated_by = self._ctx.actor_id
        await self._boms.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=product_id,
            summary=copy.BOM["audit_retired"].format(revision=bom.revision, sku=product.sku),
            changes={"bom_status": {"from": BomStatus.ACTIVE.value, "to": bom.status}},
        )
        await self._events.append(
            self._ctx,
            type=BOM_RETIRED_EVENT,
            subject_type=SUBJECT,
            subject_id=product_id,
            payload={
                "product_id": str(product_id),
                "bom_id": str(bom.id),
                "revision": bom.revision,
            },
        )

    # ------------------------------------------------------------ helpers

    async def _product(self, product_id: uuid.UUID, *, write: bool = False) -> Product:
        """The parent; for a write it is row-locked (two saves can't both take revision n+1) and
        must not be archived (409 `product_archived`, before any If-Match check)."""
        product = await (
            self._products.get_for_update(product_id) if write else self._products.get(product_id)
        )
        if product is None:
            raise NotFoundError("Product not found.", context={"product_id": str(product_id)})
        if write and product.archived_at is not None:
            raise ConflictError(copy.BOM["product_archived"], details={"code": "product_archived"})
        return product

    async def _check_lines(self, product: Product, data: BomWrite) -> None:
        """422 with the first broken rule, in line order; nothing is stored."""
        ids = [line.component_product_id for line in data.lines]
        facts = await self._boms.products(ids)
        converters = await self._converters(facts)
        seen: set[uuid.UUID] = set()
        for line_no, line in enumerate(data.lines, start=1):
            cid = line.component_product_id
            if cid in seen:
                raise _line_error("bom_duplicate_component", line_no)
            seen.add(cid)
            if cid == product.id:
                raise _line_error("bom_self_component", line_no)
            component = facts.get(cid)
            if component is None:
                raise _line_error("bom_component_not_found", line_no, component_product_id=str(cid))
            if component.archived:
                raise _line_error("bom_component_archived", line_no, sku=component.sku)
            if converters[cid].factor(line.unit) is None:
                raise _line_error(
                    "bom_unit_incompatible",
                    line_no,
                    sku=component.sku,
                    unit=line.unit,
                    component_unit=component.unit,
                )
        edges = await self._boms.active_edges()
        for line_no, cid in enumerate(ids, start=1):
            path = find_cycle(edges, product.id, [cid])
            if path is not None:
                skus = await self._boms.products(path)
                raise _line_error(
                    "bom_cycle",
                    line_no,
                    sku=facts[cid].sku,
                    path=[skus[p].sku if p in skus else str(p) for p in path],
                )

    async def _converters(
        self, products: dict[uuid.UUID, ComponentFacts]
    ) -> dict[uuid.UUID, UnitConverter]:
        """A unit converter per product: its typed conversions and the reference SI factors."""
        if not products:
            return {}
        reference = with_custom_units(
            {
                u.code: UnitFacts(u.code, u.kind, u.factor_to_base)
                for u in await self._boms.reference_units()
            },
            await self._boms.custom_units(),
        )
        rows = await self._boms.product_units(list(products))
        return {
            pid: UnitConverter(p.unit, {r.unit: r.factor for r in rows.get(pid, [])}, reference)
            for pid, p in products.items()
        }

    async def _read(self, boms: Sequence[BomWithLines]) -> builtins.list[BomRead]:
        ids = {line.component_product_id for b in boms for line in b.lines}
        facts = await self._boms.products(list(ids))
        return [
            BomRead(
                id=b.bom.id,
                product_id=b.bom.product_id,
                revision=b.bom.revision,
                status=BomStatus(b.bom.status),
                note=b.bom.note,
                created_at=b.bom.created_at,
                created_by=b.bom.created_by,
                ended_at=b.bom.ended_at,
                lines=[_line_read(line, facts[line.component_product_id]) for line in b.lines],
            )
            for b in boms
        ]


def _line_read(line: ProductBomLine, component: ComponentFacts) -> BomLineRead:
    return BomLineRead(
        id=line.id,
        line_no=line.line_no,
        component_product_id=line.component_product_id,
        component_sku=component.sku,
        component_name=component.name,
        component_unit=component.unit,
        component_archived=component.archived,
        quantity=line.quantity,
        unit=line.unit,
        scrap_pct=line.scrap_pct,
        note=line.note,
    )


def _line_error(code: str, line_no: int, **details: Any) -> UnprocessableError:
    return UnprocessableError(
        copy.BOM[code].format(line_no=line_no, **details),
        details={"code": code, "line_no": line_no, **details},
    )


def _bom_not_found(product_id: uuid.UUID) -> NotFoundError:
    return NotFoundError(
        copy.BOM["bom_not_found"],
        context={"product_id": str(product_id)},
        details={"code": "bom_not_found"},
    )
