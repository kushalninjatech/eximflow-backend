"""`paused_reason` on the credit status (#1030): why a usage limit pauses AI, from the same
decision the feature gate uses, so it equals what `/ai/features` reports."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core.ai_usage import Meter
from tests.integration.ai_credits.support import grant
from tests.integration.ai_credits.test_pause_at_zero import (
    FEATURES,
    QUESTIONS,
    feature,
    pause_mode,
    set_policy,
    use_up,
)
from tests.integration.ai_usage.support import new_key, record, set_allowance
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.asyncio

D = Decimal
PATHS = ("/api/v1/billing/credits/status", "/api/v1/billing/credits")


async def paused_reasons(client: httpx.AsyncClient, ws: Workspace) -> list[Any]:
    out = []
    for path in PATHS:
        r = await client.get(path, headers=ws.headers())
        assert r.status_code == 200, r.text
        out.append(r.json()["paused_reason"])
    return out


async def purser_reason(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.get(FEATURES, headers=ws.headers())
    assert r.status_code == 200, r.text
    reason: str = feature(r.json(), "purser")["reason"]
    return reason


async def test_credits_cap_reached(client: httpx.AsyncClient, ws: Workspace) -> None:  # AC1, AC4
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(2))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 10, new_key(QUESTIONS), feature="purser")  # 20: at the cap
    assert await paused_reasons(client, ws) == ["credits_cap_reached"] * 2
    assert await purser_reason(client, ws) == "credits_cap_reached"


async def test_allowance_exhausted(client: httpx.AsyncClient, ws: Workspace) -> None:  # AC2, AC4
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 1)
    await record(ws, Meter.ASSISTANT_QUESTIONS, 1, new_key(Meter.ASSISTANT_QUESTIONS))
    assert await paused_reasons(client, ws) == ["allowance_exhausted"] * 2
    assert await purser_reason(client, ws) == "allowance_exhausted"


async def test_credits_exhausted(client: httpx.AsyncClient, ws: Workspace) -> None:  # AC4
    await pause_mode(ws)
    await use_up(ws)
    assert await paused_reasons(client, ws) == ["credits_exhausted"] * 2
    assert await purser_reason(client, ws) == "credits_exhausted"


async def test_normal_workspace_is_null(client: httpx.AsyncClient, ws: Workspace) -> None:  # AC3
    await grant(ws, 100)
    assert await paused_reasons(client, ws) == [None, None]
    assert await purser_reason(client, ws) == "on"
