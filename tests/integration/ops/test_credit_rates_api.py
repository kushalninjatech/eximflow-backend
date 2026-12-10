"""Adding a platform-wide rate-card row from `/ops/v1` (#741, ADR 0760, ADR 0702 §1): effective
now or later, never in the past; past usage keeps its old rate; duplicates are refused.

The rate card is global: these tests run on a database of their own (`private_stack`), one meter
per test."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import Meter
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session
from app.models.ai_credits import AICreditRate
from app.models.platform_ops import OpsAudit
from tests.integration.ai_credits.support import entries, grant
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.ops.conftest import PersonFactory

D = Decimal
URL = "/ops/v1/credits/rates"


@pytest.fixture
def api_sessions(private_stack: PrivateStack) -> async_sessionmaker[AsyncSession]:
    """Every request, workspace and operator of this module on the private database."""
    return private_stack.api_sessions


async def _audits(sessions: async_sessionmaker[AsyncSession], meter: Meter) -> list[OpsAudit]:
    async with system_session(sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(OpsAudit.target_type == "credit_rate", OpsAudit.target_id == meter.value)
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


async def _rows(sessions: async_sessionmaker[AsyncSession], meter: Meter) -> list[AICreditRate]:
    async with system_session(sessions) as s:
        stmt = (
            select(AICreditRate)
            .where(AICreditRate.meter == meter.value)
            .order_by(AICreditRate.effective_from)
        )
        return list((await s.execute(stmt)).scalars())


async def test_add_rate_now_and_audit(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    meter = Meter.VOICE_MINUTES
    operator = await make_person(OperatorRole.OPERATOR)
    before = clock.now()
    r = await client.post(
        URL,
        headers=operator.headers(staff_org),
        json={"meter": meter.value, "credits_per_unit": "1.5", "note": "Carrier price change"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["meter"], body["credits_per_unit"], body["note"]) == (
        "voice_minutes",
        "1.5000",
        "Carrier price change",
    )
    effective = datetime.fromisoformat(body["effective_from"])
    assert before <= effective <= clock.now()
    rows = await _rows(api_sessions, meter)
    assert [(r.credits_per_unit, r.effective_from) for r in rows][-1] == (D("1.5"), effective)
    assert len(rows) == 2  # the seeded row stays as it was
    assert rows[0].credits_per_unit == D(1)
    (audit,) = await _audits(api_sessions, meter)
    assert audit.action == "credit_rate.added"
    assert (audit.actor_user_id, audit.actor_label) == (operator.user_id, operator.email)
    assert audit.details == {
        "credits_per_unit": "1.5",
        "effective_from": effective.isoformat(),
        "previous_rate": "1",
        "note": "Carrier price change",
    }
    # The card now shows it as the rate in force.
    card = (await client.get(URL, headers=operator.headers(staff_org))).json()
    (current,) = [c for c in card["current"] if c["meter"] == "voice_minutes"]
    assert current["credits_per_unit"] == "1.5000"


async def test_rate_never_retroactive(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    meter = Meter.AI_DRAFTS  # seeded at 2 credits each
    operator = await make_person(OperatorRole.OPERATOR)
    await grant(ws, 100)
    earlier = clock.now() - timedelta(hours=1)
    r = await client.post(
        URL,
        headers=operator.headers(staff_org),
        json={"meter": meter.value, "credits_per_unit": "3", "note": "Model price change"},
    )
    assert r.status_code == 201, r.text
    effective = datetime.fromisoformat(r.json()["effective_from"])
    old = await record(ws, meter, 1, new_key(meter), occurred_at=earlier)
    new = await record(ws, meter, 1, new_key(meter), occurred_at=effective + timedelta(seconds=1))
    assert (old.credits, new.credits) == (D(2), D(3))
    usage = await entries(ws, CreditEntryKind.USAGE)
    assert [(e.credits_per_unit, e.amount) for e in usage] == [(D(2), D(-2)), (D(3), D(-3))]


async def test_past_or_far_future_422(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    meter = Meter.TRACKED_CONTAINERS
    operator = await make_person(OperatorRole.OPERATOR)
    now = clock.now()
    cases = [
        (now - timedelta(minutes=2), "credit_rate_in_past"),
        (datetime(2026, 1, 1, tzinfo=UTC), "credit_rate_in_past"),
        (now + timedelta(days=367), "credit_rate_too_far_ahead"),
    ]
    for at, code in cases:
        r = await client.post(
            URL,
            headers=operator.headers(staff_org),
            json={
                "meter": meter.value,
                "credits_per_unit": "25",
                "effective_from": at.isoformat(),
                "note": "Synthetic",
            },
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"] == {"code": code}
    r = await client.post(
        URL,
        headers=operator.headers(staff_org),
        json={
            "meter": meter.value,
            "credits_per_unit": "25",
            "effective_from": (now - timedelta(minutes=5)).isoformat(),
            "note": "Synthetic",
        },
    )
    assert r.json()["detail"] == "A new rate can start now or later, never in the past."
    for bad in (
        {"effective_from": "2099-01-01T00:00:00"},  # no time zone
        {"credits_per_unit": "-1"},
        {"credits_per_unit": "10001"},
        {"credits_per_unit": "1.00001"},
        {"meter": "unknown"},
        {"note": ""},
        {"extra": True},
    ):
        body = {"meter": meter.value, "credits_per_unit": "25", "note": "Synthetic", **bad}
        r = await client.post(URL, headers=operator.headers(staff_org), json=body)
        assert r.status_code == 422, (bad, r.text)
    assert len(await _rows(api_sessions, meter)) == 1  # only the seeded row
    assert await _audits(api_sessions, meter) == []
    # Up to a minute back is "now" (clock skew), and a year ahead is fine.
    for at in (now - timedelta(seconds=20), now + timedelta(days=365)):
        r = await client.post(
            URL,
            headers=operator.headers(staff_org),
            json={
                "meter": meter.value,
                "credits_per_unit": "25",
                "effective_from": at.isoformat(),
                "note": "Synthetic",
            },
        )
        assert r.status_code == 201, r.text
    assert len(await _audits(api_sessions, meter)) == 2


async def test_duplicate_409(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    meter = Meter.MESSAGES_ANALYSED
    operator = await make_person(OperatorRole.OPERATOR)
    at = (clock.now() + timedelta(days=30)).replace(microsecond=0)
    body = {
        "meter": meter.value,
        "credits_per_unit": "0.75",
        "effective_from": at.isoformat(),
        "note": "Next month",
    }
    first = await client.post(URL, headers=operator.headers(staff_org), json=body)
    assert first.status_code == 201, first.text
    again = await client.post(
        URL, headers=operator.headers(staff_org), json={**body, "credits_per_unit": "0.8"}
    )
    assert again.status_code == 409, again.text
    assert again.json()["details"] == {"code": "credit_rate_exists"}
    assert again.json()["detail"] == (
        f"A rate for messages_analysed already starts at {at.isoformat()}."
    )
    rows = await _rows(api_sessions, meter)
    assert [r.credits_per_unit for r in rows] == [D("0.5"), D("0.75")]
    assert len(await _audits(api_sessions, meter)) == 1
