"""Data-residency notes (ADR 0230): read-only views of a pack's `residency` facts, per country and
per legal entity of the workspace, next to the workspace's hosting cell. Never blocks, never
writes; a pack without residency facts answers with empty lists (nothing is invented)."""

from __future__ import annotations

from app.core import copy
from app.core.exceptions import NotFoundError
from app.core.tenancy import TenantContext
from app.packs.registry import GLOBAL_CODE, get_pack, has_deep_pack
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.schemas.residency import (
    CountryResidencyRead,
    EntityResidencyRead,
    WorkspaceResidencyRead,
)
from app.services.pack_facts import residency as residency_of
from app.services.payments_support import tenant_today


class ResidencyService:
    def __init__(
        self, ctx: TenantContext, tenants: TenantRepository, entities: LegalEntityRepository
    ) -> None:
        self._ctx = ctx
        self._tenants = tenants
        self._entities = entities

    async def for_country(self, code: str) -> CountryResidencyRead:
        key = code.strip()
        if key != GLOBAL_CODE and not has_deep_pack(key) and key.upper() != "EU":
            raise NotFoundError(copy.PAYMENTS["pack_not_found"].format(code=key.upper()))
        tenant = await self._tenants.get(self._ctx.tenant_id)
        facts = residency_of(get_pack(key).residency, tenant_today(tenant))
        return CountryResidencyRead(
            country=key.upper() if key != GLOBAL_CODE else key,
            suggested_cells=facts.suggested_cells if facts else [],
            rules=facts.rules if facts else [],
        )

    async def for_workspace(self) -> WorkspaceResidencyRead:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        assert tenant is not None
        today = tenant_today(tenant)
        entities: list[EntityResidencyRead] = []
        scope = self._ctx.entity_scope  # ADR 0130: a member sees only their entities
        for entity in await self._entities.all_live():
            if scope is not None and entity.id not in scope:
                continue
            facts = residency_of(get_pack(entity.country).residency, today)
            cells = facts.suggested_cells if facts else []
            entities.append(
                EntityResidencyRead(
                    entity_id=entity.id,
                    country=entity.country,
                    suggested_cells=cells,
                    matches_suggestion=not cells or tenant.home_cell in cells,
                    rules=facts.rules if facts else [],
                )
            )
        return WorkspaceResidencyRead(home_cell=tenant.home_cell, entities=entities)
