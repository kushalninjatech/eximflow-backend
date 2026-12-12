"""Bill-of-materials data access (tenant-scoped through RLS; ADR 0730)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.bom_constants import BomStatus
from app.models.bom import ProductBom, ProductBomLine
from app.models.master_list import MasterListEntry
from app.models.product import Product
from app.models.product_catalog import ProductUnit
from app.models.reference import Unit
from app.repositories.base import BaseRepository
from app.repositories.master_list import custom_unit_entries


@dataclass(frozen=True)
class ComponentFacts:
    """What a BOM line shows and checks about a product."""

    id: uuid.UUID
    sku: str
    name: str
    unit: str
    archived: bool


# The unique indexes a concurrent save of the same product trips (anything else is a bug).
_REVISION_INDEXES = ("uq_product_boms_revision", "uq_product_boms_active")


class RevisionTakenError(Exception):
    """Another save inserted this revision (or an active one) first."""


@dataclass
class BomWithLines:
    """A revision with its lines in `line_no` order."""

    bom: ProductBom
    lines: builtins.list[ProductBomLine] = field(default_factory=list)


class BomRepository(BaseRepository[ProductBom]):
    model = ProductBom

    async def lock_writes(self, tenant_id: uuid.UUID) -> None:
        """Serialise BOM writes of one workspace until the transaction ends, so two saves that
        would close a cycle together (`A {B}` and `B {A}`) can't both pass the cycle walk."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"bom:{tenant_id}"},
        )

    async def active(self, product_id: uuid.UUID, *, lock: bool = False) -> ProductBom | None:
        stmt = select(ProductBom).where(
            ProductBom.product_id == product_id, ProductBom.status == BomStatus.ACTIVE.value
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def revisions(self, product_id: uuid.UUID) -> builtins.list[BomWithLines]:
        """Every revision of the product's BOM, newest first, with its lines."""
        stmt = (
            select(ProductBom)
            .where(ProductBom.product_id == product_id)
            .order_by(ProductBom.revision.desc())
        )
        boms = list((await self.db.execute(stmt)).scalars())
        return await self._with_lines(boms)

    async def with_lines(self, bom: ProductBom) -> BomWithLines:
        return (await self._with_lines([bom]))[0]

    async def next_revision(self, product_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(ProductBom.revision), 0)).where(
            ProductBom.product_id == product_id
        )
        return int((await self.db.execute(stmt)).scalar_one()) + 1

    async def add_with_lines(
        self, bom: ProductBom, lines: Sequence[ProductBomLine]
    ) -> BomWithLines:
        self.db.add(bom)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            if any(name in str(exc.orig) for name in _REVISION_INDEXES):
                raise RevisionTakenError from exc
            raise
        for line in lines:
            line.bom_id = bom.id
            self.db.add(line)
        await self.db.flush()
        return BomWithLines(bom, sorted(lines, key=lambda line: line.line_no))

    async def active_for(self, product_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, BomWithLines]:
        """The active BOM (with lines) of each product that has one (#674 explodes these)."""
        if not product_ids:
            return {}
        stmt = select(ProductBom).where(
            ProductBom.product_id.in_(set(product_ids)),
            ProductBom.status == BomStatus.ACTIVE.value,
        )
        boms = list((await self.db.execute(stmt)).scalars())
        return {b.bom.product_id: b for b in await self._with_lines(boms)}

    async def active_components(self, product_id: uuid.UUID) -> builtins.list[ProductBomLine]:
        """The lines of the product's active BOM (empty when it has none)."""
        stmt = (
            select(ProductBomLine)
            .join(ProductBom, ProductBom.id == ProductBomLine.bom_id)
            .where(
                ProductBom.product_id == product_id,
                ProductBom.status == BomStatus.ACTIVE.value,
            )
            .order_by(ProductBomLine.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def active_edges(self) -> builtins.list[tuple[uuid.UUID, uuid.UUID]]:
        """Every (product, component) pair of the workspace's active BOMs (the cycle walk)."""
        stmt = (
            select(ProductBom.product_id, ProductBomLine.component_product_id)
            .join(ProductBomLine, ProductBomLine.bom_id == ProductBom.id)
            .where(ProductBom.status == BomStatus.ACTIVE.value)
        )
        return [(r[0], r[1]) for r in (await self.db.execute(stmt)).all()]

    async def products(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ComponentFacts]:
        """Products by id, archived ones too (another workspace's ids are simply absent)."""
        if not ids:
            return {}
        stmt = select(Product).where(Product.id.in_(set(ids)))
        return {
            p.id: ComponentFacts(p.id, p.sku, p.name, p.unit, p.archived_at is not None)
            for p in (await self.db.execute(stmt)).scalars()
        }

    async def product_units(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ProductUnit]]:
        out: dict[uuid.UUID, builtins.list[ProductUnit]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = select(ProductUnit).where(ProductUnit.product_id.in_(set(ids)))
        for row in (await self.db.execute(stmt)).scalars():
            out.setdefault(row.product_id, []).append(row)
        return out

    async def reference_units(self) -> builtins.list[Unit]:
        return list((await self.db.execute(select(Unit))).scalars())

    async def custom_units(self) -> builtins.list[MasterListEntry]:
        return await custom_unit_entries(self.db)

    async def _with_lines(self, boms: builtins.list[ProductBom]) -> builtins.list[BomWithLines]:
        if not boms:
            return []
        stmt = (
            select(ProductBomLine)
            .where(ProductBomLine.bom_id.in_([b.id for b in boms]))
            .order_by(ProductBomLine.bom_id, ProductBomLine.line_no)
        )
        by_bom: dict[uuid.UUID, builtins.list[ProductBomLine]] = {b.id: [] for b in boms}
        for line in (await self.db.execute(stmt)).scalars():
            by_bom[line.bom_id].append(line)
        return [BomWithLines(b, by_bom[b.id]) for b in boms]
