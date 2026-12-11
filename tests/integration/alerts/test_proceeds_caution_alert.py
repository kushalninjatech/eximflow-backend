"""The `proceeds_caution_risk` alert kind (#885) over HTTP: open shipping bills near or past the
IN pack's restriction on further exports (FEMA 23(R)/2026-RB Reg 13, 12 months after the due
date), permissions, hidden amounts, entity scope, isolation and snoozing. Synthetic data.
Today is 2026-12-11 (frozen); IN invoices issued before 2025-11-14 fall due nine months later."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.access_policy import AccessPolicy
from app.core.constants import Role
from app.core.money_constants import AlertSeverity
from app.db.session import tenant_session
from app.repositories.identity import TenantRepository
from app.services.alerts.registry import AlertContext
from app.services.alerts.sources.proceeds_caution import ProceedsCautionSource
from tests.integration.alerts.test_alerts_api import ALERTS, _ctx, _rows, codes, feed, key
from tests.integration.conftest import Workspace
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.support import API, ok
from tests.integration.payments.test_export_proceeds_api import _bill, _deadline

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
TODAY = NOW.date()
KIND = "proceeds_caution_risk"
LABEL = "Further exports only against full advance payment or an irrevocable letter of credit"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _items(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    page = await feed(client, headers, kind=[KIND], include_snoozed="true")
    items: list[dict[str, Any]] = page["items"]
    assert all(i["kind"] == KIND for i in items)
    return items


def _by_bill(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["subject"]["id"]: i for i in items}


async def _near(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    """Invoice due 2025-12-20, unpaid: the restriction applies from 2026-12-20 (in 9 days)."""
    return await _bill(client, ws, amount="7400.00", issued="2025-03-20", **kw)


async def _past(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """Invoice due 2025-11-30 (an open realisation record's deadline), 100 of 1000 received."""
    made = await _bill(client, ws, amount="1000.00", paid="100.00", issued="2025-02-28")
    for record_id in made["records"]:
        await _deadline(ws, record_id, "2025-11-30")
    return made


# ---------------------------------------------------------------- AC3


async def test_warning_and_critical_bills(client: httpx.AsyncClient, ws: Workspace) -> None:
    near = await _near(client, ws)
    past = await _past(client, ws)
    items = await _items(client, ws.headers())
    by_bill = _by_bill(items)
    assert set(by_bill) == {near["sb"]["id"], past["sb"]["id"]}

    warning = by_bill[near["sb"]["id"]]
    number = near["sb"]["number"]
    assert warning["key"] == key(KIND, "customs_declaration", near["sb"]["id"])
    assert warning["severity"] == AlertSeverity.WARNING.value
    assert warning["due_on"] == "2026-12-20"
    assert warning["days_left"] == 9
    assert warning["subject"] == {
        "type": "customs_declaration",
        "id": near["sb"]["id"],
        "ref": number,
        "href": f"/payments/realisation/countdown?declaration_id={near['sb']['id']}",
    }
    assert warning["title"] == f"Proceeds of shipping bill {number}: {LABEL} from 20 Dec 2026"
    assert warning["message"].startswith("Rhein Chemie Synthetic GmbH")
    assert warning["message"].endswith(" · USD 7,400.00 not yet realised")
    assert warning["amount"] == {"currency": "USD", "amount": "7400.0000"}
    assert warning["kind_label"] == "Unrealised proceeds near the regulator's limit"
    assert [a["code"] for a in warning["actions"]] == ["open", "snooze", "assign"]

    critical = by_bill[past["sb"]["id"]]
    assert critical["severity"] == AlertSeverity.CRITICAL.value
    assert critical["due_on"] == "2026-11-30"
    assert critical["title"].endswith(f"{LABEL} from 30 Nov 2026")
    assert critical["message"].endswith(" · USD 900.00 not yet realised")
    # Most urgent first: critical before warning.
    assert [i["subject"]["id"] for i in items] == [past["sb"]["id"], near["sb"]["id"]]

    # The countdown itself is unchanged: India never shows `caution`.
    page = ok(await client.get(f"{API}/export-proceeds", headers=ws.headers()))
    assert {r["band"] for r in page["items"]} == {"overdue"}
    assert page["caution_rule"]["after_days_overdue"] is None


async def test_no_alert_for_recent_or_paid_bills(client: httpx.AsyncClient, ws: Workspace) -> None:
    # Due 2026-06-01: the restriction applies from 2027-06-01, far off.
    recent = await _bill(client, ws, amount="500.00", issued="2025-09-01")
    # Due 2025-12-20 but all received (only the proof is pending): nothing outstanding.
    paid = await _bill(client, ws, amount="1000.00", paid="1000.00", issued="2025-03-20")
    # No invoice yet: no due date.
    bare = await _bill(client, ws, amount=None)
    near = await _near(client, ws)
    ids = set(_by_bill(await _items(client, ws.headers())))
    assert ids == {near["sb"]["id"]}
    assert not ids & {recent["sb"]["id"], paid["sb"]["id"], bare["sb"]["id"]}


# ---------------------------------------------------------------- AC4


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_permissions_and_amount_visibility(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    near = await _near(client, ws)
    alert = key(KIND, "customs_declaration", near["sb"]["id"])
    # Without `finance:read`: none of the kind, and it can't be snoozed.
    headers = await ws.add_member(role)
    page = await feed(client, headers)
    assert KIND not in {i["kind"] for i in page["items"]}
    denied = await client.post(f"{ALERTS}/{alert}/snooze", json={"days": 1}, headers=headers)
    assert denied.status_code in (403, 404)
    # Finance sees it, with the amount.
    finance = await ws.add_member(Role.FINANCE)
    (item,) = await _items(client, finance)
    assert item["amount"] == {"currency": "USD", "amount": "7400.0000"}

    # A member who can't see amounts gets the currency only. The feed shows this kind only to
    # members with `finance:read`, which also shows amounts, so the source is called directly.
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        tenant = await TenantRepository(s).get(ws.tenant_id)
        hidden = await ProceedsCautionSource().collect(
            s,
            AlertContext(
                today=TODAY,
                now=NOW,
                base_currency="INR",
                amounts_visible=False,
                tenant=tenant,
                policy=AccessPolicy.for_role(Role.FINANCE),
                user_id=None,
            ),
        )
    (raw,) = hidden
    assert raw.params["amount"] == "an amount in USD"
    assert "7,400" not in raw.params["amount"]


async def test_entity_scope(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    dxb = await dubai_entity(client, ws)
    home = await _near(client, ws)
    dubai = await _near(client, ws, entity_id=dxb["id"])
    assert {home["sb"]["id"], dubai["sb"]["id"]} <= set(
        _by_bill(await _items(client, ws.headers()))
    )

    finance, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    assert set(_by_bill(await _items(client, finance))) == {dubai["sb"]["id"]}
    home_key = key(KIND, "customs_declaration", home["sb"]["id"])
    r = await client.post(f"{ALERTS}/{home_key}/snooze", json={"days": 1}, headers=finance)
    assert codes(r, 404) == "alert_not_found"

    # Another workspace sees nothing of this one.
    assert await _items(client, other_ws.headers()) == []
    r = await client.post(
        f"{ALERTS}/{home_key}/snooze", json={"days": 1}, headers=other_ws.headers()
    )
    assert codes(r, 404) == "alert_not_found"


# ---------------------------------------------------------------- AC5


async def test_snooze_stores_state(client: httpx.AsyncClient, ws: Workspace) -> None:
    near = await _near(client, ws)
    alert = key(KIND, "customs_declaration", near["sb"]["id"])
    ok(await client.post(f"{ALERTS}/{alert}/snooze", json={"days": 3}, headers=ws.headers()))
    stored = await _rows(
        ws,
        "SELECT kind, subject_type, subject_id, snoozed_until FROM alert_states"
        " WHERE alert_key = :k",
        k=alert,
    )
    assert len(stored) == 1
    kind, subject_type, subject_id, until = stored[0]
    assert (kind, subject_type, str(subject_id)) == (KIND, "customs_declaration", near["sb"]["id"])
    assert until is not None
    assert until.date() >= date(2026, 12, 14)
    # Snoozed: out of the default feed, back with include_snoozed.
    default = await feed(client, ws.headers(), kind=[KIND])
    assert alert not in {i["key"] for i in default["items"]}
    (item,) = await _items(client, ws.headers())
    assert item["snoozed_until"] is not None
