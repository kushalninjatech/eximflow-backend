"""The platform AI credit policy defaults in `/ops/v1` (#741, ADR 0760): read without a row, write
with an `ops_audit` row, typo guards, and who may call the six routes.

The platform default is global: these tests run on a database of their own (`private_stack`) and
remove the setting after each test, so no other test ever sees a changed default."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session
from app.models.platform_ops import OpsAudit
from app.models.platform_settings import PlatformSetting
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.ops.conftest import PersonFactory

D = Decimal
URL = "/ops/v1/credits/policy"
API_KEY = "efk_" + "a" * 16 + "." + "B" * 43
VALID: dict[str, Any] = {
    "monthly_grant": "2000",
    "rollover": True,
    "at_zero": "pause",
    "runaway_multiple": "10",
    "low_ratio": "0.25",
}


@pytest.fixture
def api_sessions(private_stack: PrivateStack) -> async_sessionmaker[AsyncSession]:
    """Every request, workspace and operator of this module on the private database."""
    return private_stack.api_sessions


@pytest.fixture(autouse=True)
async def _no_platform_default(private_stack: PrivateStack) -> AsyncIterator[None]:
    yield
    async with private_stack.owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM platform_settings WHERE key = 'ai_credit_policy'"))


@pytest.fixture
def since() -> datetime:
    """This test's start: the module's database is shared by its tests."""
    return clock.now()


async def _audits(sessions: async_sessionmaker[AsyncSession], since: datetime) -> list[OpsAudit]:
    """`ops_audit` rows about the credit policy written since `since`."""
    async with system_session(sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(
                OpsAudit.action.in_(
                    [
                        "credit_policy.defaults_changed",
                        "credit_policy.override_set",
                        "credit_policy.override_cleared",
                        "credit_rate.added",
                    ]
                ),
                OpsAudit.at >= since,
            )
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


async def test_defaults_without_row(
    client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    r = await client.get(URL, headers=reviewer.headers(staff_org))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "policy": {
            "monthly_grant": "1500.0000",
            "rollover": False,
            "at_zero": "continue_and_alert",
            "runaway_multiple": "5.00",
            "low_ratio": "0.2000",
            "pauses_at_zero": False,
        },
        "is_default": True,
        "updated_at": None,
        "updated_by_email": None,
    }


async def test_put_defaults_stores_and_audits(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.put(URL, headers=operator.headers(staff_org), json=VALID)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["policy"] == {
        "monthly_grant": "2000.0000",
        "rollover": True,
        "at_zero": "pause",
        "runaway_multiple": "10.00",
        "low_ratio": "0.2500",
        "pauses_at_zero": True,
    }
    assert (body["is_default"], body["updated_by_email"]) == (False, operator.email)
    assert body["updated_at"] is not None
    async with system_session(api_sessions) as s:
        row = await s.get(PlatformSetting, "ai_credit_policy")
        assert row is not None
        assert row.value == {
            "monthly_grant": "2000",
            "rollover": True,
            "at_zero": "pause",
            "runaway_multiple": "10",
            "low_ratio": "0.25",
        }
        assert row.updated_by == operator.user_id
    (audit,) = await _audits(api_sessions, since)
    assert (audit.action, audit.target_id) == ("credit_policy.defaults_changed", "ai_credit_policy")
    assert (audit.actor_user_id, audit.actor_label) == (operator.user_id, operator.email)
    assert audit.details == {
        "before": {
            "monthly_grant": "1500",
            "rollover": False,
            "at_zero": "continue_and_alert",
            "runaway_multiple": "5",
            "low_ratio": "0.2",
        },
        "after": row.value,
    }
    # A reader sees the stored default; a second change audits the stored one as "before".
    assert (await client.get(URL, headers=operator.headers(staff_org))).json() == body
    r = await client.put(
        URL, headers=operator.headers(staff_org), json={**VALID, "monthly_grant": "0"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["policy"]["monthly_grant"] == "0.0000"
    audits = await _audits(api_sessions, since)
    assert len(audits) == 2
    assert audits[1].details["before"]["monthly_grant"] == "2000"
    assert audits[1].details["after"]["monthly_grant"] == "0"


@pytest.mark.parametrize(
    "change",
    [
        {"monthly_grant": "-1"},
        {"monthly_grant": "1000000.0001"},
        {"monthly_grant": "1000001"},
        {"monthly_grant": "1.00001"},
        {"runaway_multiple": "0.99"},
        {"runaway_multiple": "1001"},
        {"runaway_multiple": "2.555"},
        {"low_ratio": "-0.01"},
        {"low_ratio": "1"},
        {"low_ratio": "0.12345"},
        {"at_zero": "stop"},
        {"monthly_grant": None},
        {"unknown_field": 1},
        {"__drop__": "rollover"},
    ],
)
async def test_put_defaults_422_typo_guards(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    since: datetime,
    staff_org: str,
    make_person: PersonFactory,
    change: dict[str, Any],
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    body = dict(VALID)
    if "__drop__" in change:
        del body[change["__drop__"]]
    else:
        body.update(change)
    r = await client.put(URL, headers=operator.headers(staff_org), json=body)
    assert r.status_code == 422, r.text
    assert r.headers["content-type"] == "application/problem+json"
    assert await _audits(api_sessions, since) == []
    got = (await client.get(URL, headers=operator.headers(staff_org))).json()
    assert got["is_default"] is True


def _routes(ws_id: uuid.UUID) -> list[tuple[str, str, dict[str, Any] | None]]:
    ws_url = f"/ops/v1/workspaces/{ws_id}/credits/policy"
    override = {
        "monthly_grant": "5000",
        "rollover": None,
        "at_zero": None,
        "runaway_multiple": None,
        "low_ratio": None,
    }
    rate = {"meter": "voice_minutes", "credits_per_unit": "1.5", "note": "Synthetic"}
    return [
        ("GET", URL, None),
        ("PUT", URL, VALID),
        ("GET", ws_url, None),
        ("PUT", ws_url, override),
        ("DELETE", ws_url, None),
        ("POST", "/ops/v1/credits/rates", rate),
    ]


async def test_member_token_and_api_key_403(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    since: datetime,
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    stranger = await make_person()  # in the staff organisation, not an operator
    extra = {"If-Match": 'W/"0"'}
    for method, path, body in _routes(ws.tenant_id):
        for headers in (
            ws.headers(),  # a workspace member's token
            {"Authorization": f"Bearer {API_KEY}"},  # a workspace API key
            stranger.headers(staff_org),
        ):
            r = await client.request(method, path, headers={**headers, **extra}, json=body)
            assert r.status_code == 403, (method, path, r.text)
            assert r.json()["details"] == {"code": "operator_only"}
        # Nothing of it is reachable under the tenant API.
        r = await client.request(
            method, path.replace("/ops/v1", "/api/v1"), headers=ws.headers(), json=body
        )
        assert r.status_code in (404, 405), (method, path, r.status_code)
    assert await _audits(api_sessions, since) == []


async def test_reviewer_reads_only(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    since: datetime,
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    headers = {**reviewer.headers(staff_org), "If-Match": 'W/"0"'}
    for method, path, body in _routes(ws.tenant_id):
        r = await client.request(method, path, headers=headers, json=body)
        if method == "GET":
            assert r.status_code == 200, (path, r.text)
        else:
            assert r.status_code == 403, (method, path, r.text)
            assert r.json()["details"] == {"code": "operator_only"}
    assert await _audits(api_sessions, since) == []
