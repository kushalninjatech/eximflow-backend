"""The missing-document scan reads the rules in force on the shipment's ETD (#732)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.db.session import tenant_session
from app.rules.requirements import ShipmentFacts
from app.schemas.rule_pack import RequiredDocumentsPreview
from app.services.rule_pack_service import RulePackService
from tests.integration.compose.support import world
from tests.integration.compose.test_follow_ups import ETD, _service, sys_ctx
from tests.integration.conftest import Workspace

NOW = datetime(2031, 3, 1, 12, 0, tzinfo=UTC)


async def test_ac6_follow_up_scan_reads_rules_on_the_etd(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await world(client, ws, owner_id=ws.owner_id, etd=ETD)
    shipment_id = uuid.UUID(w.shipment["id"])
    seen: list[tuple[Any, Any]] = []
    original = RulePackService.preview

    async def spy(self: RulePackService, facts: ShipmentFacts) -> RequiredDocumentsPreview:
        result = await original(self, facts)
        seen.append((facts.on_date, result.on_date))
        return result

    monkeypatch.setattr(RulePackService, "preview", spy)

    async def scan() -> None:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            with clock.frozen_at(NOW):
                await (await _service(ws, s)).scan_missing_documents(shipment_id)

    await scan()
    assert seen == [(ETD.date(), ETD.date())]

    seen.clear()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(text("UPDATE shipments SET etd = NULL WHERE id = :id"), {"id": shipment_id})
    await scan()
    assert seen == [(None, NOW.date())]
