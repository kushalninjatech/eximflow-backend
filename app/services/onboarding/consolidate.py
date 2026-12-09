"""Consolidation: raw proposals of a batch folded into the ones a person reviews (ADR 0724).

#689 replaces the stub body (merging across files, validation, duplicates, batch summary).
"""

from __future__ import annotations

import uuid

from app.core import clock, copy
from app.core.exceptions import NotFoundError
from app.core.onboarding_constants import ProposalStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.onboarding_import import onboarding_repositories
from app.services.onboarding.handlers import ConsolidationSummary


async def consolidate(
    ctx: TenantContext, sessions: SessionMaker, onboarding_import_id: uuid.UUID
) -> ConsolidationSummary:
    """Stub: in one tenant transaction every `raw` proposal of the batch becomes `proposed`
    (1:1) and the batch records when it was consolidated."""
    async with onboarding_repositories(ctx, sessions) as repos:
        batch = await repos.imports.get_locked(onboarding_import_id)
        if batch is None:
            raise NotFoundError(copy.ONBOARDING_IMPORT["not_found"])
        raw = await repos.proposals.raw_for_batch(onboarding_import_id)
        for proposal in raw:
            proposal.status = ProposalStatus.PROPOSED
        batch.last_consolidated_at = clock.now()
        await repos.imports.flush()
        return ConsolidationSummary(proposed=len(raw), merged=0, duplicates=0, invalid=0)
