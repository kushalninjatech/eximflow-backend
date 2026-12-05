"""The licence register's list (#500, ADR 0455), hermetic: `q` and a member's entity scope go to
the repository's SQL search in one call per request (no walk of the register in Python)."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core.constants import ActorType
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.export_controls import ExportLicence
from app.services.export_controls.licence_service import (
    ExportLicenceRepositories,
    ExportLicenceService,
)

HOME = uuid.uuid4()
BRANCH = uuid.uuid4()


class FakeLicences:
    """Records every `search` call; the first answers an empty page with a next cursor (a walk
    of the register would call again, and get the last page)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kw: Any) -> tuple[list[ExportLicence], str | None]:
        self.calls.append(kw)
        return [], "next-page" if len(self.calls) == 1 else None


def service(licences: FakeLicences, scope: frozenset[uuid.UUID] | None) -> ExportLicenceService:
    ctx = TenantContext(
        tenant_id=uuid.uuid4(),
        actor_type=ActorType.HUMAN,
        actor_id=uuid.uuid4(),
        entity_id=HOME,
        entity_scope=scope,
    )
    drawdowns = AsyncMock()
    drawdowns.for_licences = AsyncMock(return_value={})
    tenants = AsyncMock()
    tenants.get = AsyncMock(return_value=None)
    repos = ExportLicenceRepositories(
        licences=licences,  # type: ignore[arg-type]
        drawdowns=drawdowns,
        statements=AsyncMock(),
        packs=AsyncMock(),
        tenants=tenants,
        entities=AsyncMock(),
        documents=AsyncMock(),
        lookups=AsyncMock(),
        audit=AsyncMock(),
        events=AsyncMock(),
    )
    return ExportLicenceService(ctx, repos, frozenset({Permission.TRADE_READ}))


@pytest.mark.parametrize(
    ("scope", "q", "needle"),
    [
        (frozenset({HOME, BRANCH}), "  Nordic ", "Nordic"),
        (frozenset({HOME}), None, None),
        (None, "5A002", "5A002"),
        (None, "   ", None),
    ],
)
async def test_list_searches_once_with_q_and_the_entity_scope(
    scope: frozenset[uuid.UUID] | None, q: str | None, needle: str | None
) -> None:
    licences = FakeLicences()
    page = await service(licences, scope).list(q=q, regime="ear", cursor="c1", limit=1)
    assert len(licences.calls) == 1
    [call] = licences.calls
    assert call["q"] == needle
    assert call["entity_ids"] == scope
    assert (call["regime"], call["cursor"], call["limit"]) == ("EAR", "c1", 1)
    assert page.items == []
    assert page.next_cursor == "next-page"
