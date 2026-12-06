"""Case overdue alerts in the owner's language (#571, ADR 0419)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core import clock
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.cases.test_cases_api import make_case
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import NOW, customer
from tests.integration.records.conftest import API, ok
from tests.integration.timer_language_support import EN_FOOTER, ES_FOOTER, sent_to


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _overdue_note(client: httpx.AsyncClient, ws: Workspace, language: str | None) -> str:
    if language:
        ok(await client.patch(f"{API}/me", json={"language": language}, headers=ws.headers()))
    ok(
        await client.put(
            f"{API}/me/notification-preferences",
            json={"channels": {"expiry_reminder": {"in_app": True, "email": True}}},
            headers=ws.headers(),
        )
    )
    case = await make_case(client, ws, await customer(client, ws), priority="urgent")
    late = datetime(2026, 12, 1, 14, 0, tzinfo=UTC) + timedelta(minutes=1)
    service = TimerDispatchService(ws.sessions)
    with clock.frozen_at(late):
        assert (await service.fire_due(ctx(ws), now=late)).fired == 1
        assert (await service.fire_due(ctx(ws), now=late)).fired == 0  # redelivery
    sent = await sent_to(ws, case["id"])
    assert list(sent) == [ws.owner_id]
    return sent[ws.owner_id].body_text


async def test_ac1_ac2_overdue_alert_in_the_owners_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    assert (await _overdue_note(client, ws, "es")).endswith(ES_FOOTER)


async def test_ac1_an_owner_without_a_language_gets_english(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    assert (await _overdue_note(client, ws, None)).endswith(EN_FOOTER)
