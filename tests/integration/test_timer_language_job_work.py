"""Job-work return reminders in each recipient's language (#571, ADR 0419)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.buying.support import NOW, ctx
from tests.integration.buying.test_job_work_api import World, _with_period, sent
from tests.integration.buying.test_job_work_api import w as w
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, member_id, ok
from tests.integration.timer_language_support import (
    EN_FOOTER,
    ES_FOOTER,
    ES_MARK,
    sent_to,
    spanish_expiry_title,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_ac1_ac2_return_reminder_in_each_members_language(
    client: httpx.AsyncClient,
    ws: Workspace,
    w: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spanish_expiry_title(monkeypatch)
    es_h = await ws.add_member(Role.OPS, name="Lucia Synthetic")
    en_h = await ws.add_member(Role.OPS, name="Ravi Synthetic")
    await ok(await client.patch(f"{API}/me", json={"language": "es"}, headers=es_h))
    for h in (es_h, en_h):
        await ok(
            await client.put(
                f"{API}/me/notification-preferences",
                json={"channels": {"expiry_reminder": {"in_app": True, "email": True}}},
                headers=h,
            )
        )
    es, en = await member_id(ws, es_h), await member_id(ws, en_h)
    monkeypatch.setattr("app.services.job_work_service.get_pack", _with_period(40))
    order, _iss, _ = await sent(client, ws, w, "100")
    later = NOW + timedelta(days=11)
    service = TimerDispatchService(ws.sessions)
    with clock.frozen_at(later):
        assert (await service.fire_due(ctx(ws), now=later)).fired >= 1
        assert (await service.fire_due(ctx(ws), now=later)).fired == 0  # redelivery
    got = await sent_to(ws, order["id"])
    assert {es, en} <= set(got)
    assert got[es].title.startswith(ES_MARK)
    assert not got[en].title.startswith(ES_MARK)
    assert got[es].body_text.endswith(ES_FOOTER)
    assert got[en].body_text.endswith(EN_FOOTER)
    assert "100 KGM still out" in got[en].title
