"""Per-proposal checks that consolidation (#689) and review (#690) both run (ADR 0724).

#689 replaces the stub body: pack tax ids, HS codes, and duplicates of existing records.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.onboarding_import import OnboardingProposal


@dataclass(frozen=True, slots=True)
class Issue:
    field: str | None
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class Validation:
    errors: tuple[Issue, ...] = ()
    warnings: tuple[Issue, ...] = ()
    duplicate_of: tuple[str, uuid.UUID] | None = None  # (record type, id) of an existing record
    duplicate_reason: str | None = None


async def validate_proposals(
    ctx: TenantContext,
    session: DbSession,
    *,
    home_country: str,
    proposals: Sequence[OnboardingProposal],
) -> dict[uuid.UUID, Validation]:
    """Stub: every proposal passes with nothing to say."""
    del ctx, session, home_country
    return {p.id: Validation() for p in proposals}
