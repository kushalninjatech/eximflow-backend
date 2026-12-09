"""Issued documents know when the data they were built from has changed (#649, ADR 0711).

A change to a shipment, order, invoice, party or our company schedules a debounced timer; the
timer recomputes the flag by loading master data again and comparing it with the `master` block
the document was built from. The tests drive the real timer dispatcher with a frozen clock (the
debounce key carries the minute, so each change in the tests sits in its own minute).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.services import compose_staleness_hooks
from app.services.timer_dispatch_service import FireReport, TimerDispatchService
from tests.access_support import IN_ACCOUNT, IN_SWIFT
from tests.integration.compose.support import GENERATED, World, generate, get, post, world
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.platform_access.support import assign, create_role, member_id

API = "/api/v1"
KIND = "compose.staleness_check"
LUT = {"type_code": "LUT", "number": "AD270426001234X", "valid_to": "2099-03-31"}


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


# ---------------------------------------------------------------- helpers


async def rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def scalar(ws: Workspace, sql: str, **params: Any) -> Any:
    return (await rows(ws, sql, **params))[0][0]


async def patch(client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any]) -> Any:
    current = await get(client, ws, url)
    r = await client.patch(
        url, json=body, headers={**ws.headers(), "If-Match": f'W/"{current["version"]}"'}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def issue_ci(client: httpx.AsyncClient, ws: Workspace, w: World) -> dict[str, Any]:
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    await client.post(f"{API}/registrations", json=LUT, headers=ws.headers())  # once per tenant
    r = await client.post(f"{API}/documents/{gen['document_id']}/finalize", headers=ws.headers())
    assert r.status_code == 200, r.text
    issued = await get(client, ws, f"{GENERATED}/{gen['id']}")
    assert issued["status"] == "issued", issued
    return dict(issued)


async def fire(ws: Workspace, at: datetime) -> FireReport:
    with clock.frozen_at(at):
        return await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)


async def change_consignee(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, name: str, at: datetime
) -> None:
    with clock.frozen_at(at):
        await patch(
            client,
            ws,
            f"{API}/shipments/{shipment_id}",
            {"consignee_text": f"{name}\nQuay 9, Rotterdam"},
        )


async def events_of(ws: Workspace, generated_id: str) -> list[bool]:
    found = await rows(
        ws,
        "SELECT payload->>'out_of_date' FROM domain_events "
        "WHERE type = 'document.out_of_date_changed' AND payload->>'generated_document_id' = :g "
        "ORDER BY created_at, id",
        g=generated_id,
    )
    return [r[0] == "true" for r in found]


async def doc(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> dict[str, Any]:
    return dict(await get(client, ws, f"{GENERATED}/{generated_id}"))


# ---------------------------------------------------------------- AC2


async def test_a_shipment_change_flags_the_issued_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await issue_ci(client, ws, w)
    assert ci["out_of_date"] is False
    assert ci["changed_fields"] == []
    assert ci["staleness_checked_at"] is None

    await change_consignee(client, ws, sid, "Synthetic Receivers BV", t0)
    assert (await fire(ws, t0 + timedelta(minutes=3))).fired >= 1

    flagged = await doc(client, ws, ci["id"])
    assert flagged["out_of_date"] is True
    assert flagged["changed_fields"]
    assert all(p.startswith("master.") for p in flagged["changed_fields"])
    assert any("consignee" in p for p in flagged["changed_fields"])
    assert flagged["staleness_checked_at"] is not None
    # The data editor's ETag is not touched by a check.
    assert (
        await scalar(
            ws, "SELECT version FROM generated_documents WHERE id = :i", i=uuid.UUID(ci["id"])
        )
        == 1
    )
    assert await events_of(ws, ci["id"]) == [True]
    # Running the check again changes nothing and emits nothing (redelivery).
    assert (await fire(ws, t0 + timedelta(minutes=4))).failed == 0
    assert await events_of(ws, ci["id"]) == [True]
    payload = (
        await rows(
            ws,
            "SELECT payload FROM domain_events WHERE type = 'document.out_of_date_changed' "
            "AND payload->>'generated_document_id' = :g",
            g=ci["id"],
        )
    )[0][0]
    assert payload["document_type_code"] == "CI"
    assert payload["shipment_id"] == sid
    assert payload["changed_count"] == len(flagged["changed_fields"])
    assert set(payload) == {
        "generated_document_id",
        "document_type_code",
        "shipment_id",
        "out_of_date",
        "changed_count",
    }


async def test_changing_it_back_clears_the_flag(client: httpx.AsyncClient, ws: Workspace) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    sid = w.shipment["id"]
    original = "Original Receivers BV\nQuay 1, Rotterdam"
    await patch(client, ws, f"{API}/shipments/{sid}", {"consignee_text": original})
    ci = await issue_ci(client, ws, w)

    await change_consignee(client, ws, sid, "Synthetic Receivers BV", t0)
    await fire(ws, t0 + timedelta(minutes=3))
    assert (await doc(client, ws, ci["id"]))["out_of_date"] is True

    with clock.frozen_at(t0 + timedelta(minutes=10)):
        await patch(client, ws, f"{API}/shipments/{sid}", {"consignee_text": original})
    await fire(ws, t0 + timedelta(minutes=13))
    cleared = await doc(client, ws, ci["id"])
    assert cleared["out_of_date"] is False
    assert cleared["changed_fields"] == []
    assert await events_of(ws, ci["id"]) == [True, False]


# ---------------------------------------------------------------- AC3


async def test_proposed_documents_are_not_flagged(client: httpx.AsyncClient, ws: Workspace) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    sid = w.shipment["id"]
    issued = await issue_ci(client, ws, w)
    proposed = await generate(client, ws, "PL", shipment_id=sid)
    assert proposed["status"] != "issued"
    await change_consignee(client, ws, sid, "Synthetic Receivers BV", t0)
    assert await scalar(ws, "SELECT count(*) FROM timers WHERE kind = :k", k=KIND) == 1
    await fire(ws, t0 + timedelta(minutes=3))
    assert (await doc(client, ws, issued["id"]))["out_of_date"] is True
    other = await doc(client, ws, proposed["id"])
    assert other["out_of_date"] is False
    assert other["staleness_checked_at"] is None  # never even checked


async def test_a_party_change_flags_only_its_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now()
    w1 = await world(client, ws)
    w2 = await world(client, ws)
    ci1 = await issue_ci(client, ws, w1)
    ci2 = await issue_ci(client, ws, w2)
    with clock.frozen_at(t0):
        await patch(
            client,
            ws,
            f"{API}/parties/{w1.customer}",
            {"legal_name": "Renamed Synthetic Buyer GmbH"},
        )
    await fire(ws, t0 + timedelta(minutes=3))
    one = await doc(client, ws, ci1["id"])
    assert one["out_of_date"] is True
    assert any(p.startswith("master.buyer") for p in one["changed_fields"])
    assert (await doc(client, ws, ci2["id"]))["out_of_date"] is False


async def test_a_company_change_flags_recent_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    ci = await issue_ci(client, ws, w)
    entities = (await get(client, ws, f"{API}/entities"))["items"]
    default = next(e for e in entities if e["is_default"])
    with clock.frozen_at(t0):
        await patch(
            client,
            ws,
            f"{API}/entities/{default['id']}",
            {"legal_name": "Synthetic Exports Renamed Private Limited"},
        )
    await fire(ws, t0 + timedelta(minutes=3))
    flagged = await doc(client, ws, ci["id"])
    assert flagged["out_of_date"] is True
    assert any(p.startswith("master.seller") for p in flagged["changed_fields"])


# ---------------------------------------------------------------- AC4


async def test_no_timer_without_issued_documents(client: httpx.AsyncClient, ws: Workspace) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    await generate(client, ws, "CI", shipment_id=w.shipment["id"])  # proposed only
    await change_consignee(client, ws, w.shipment["id"], "Synthetic Receivers BV", t0)
    assert await scalar(ws, "SELECT count(*) FROM timers WHERE kind = :k", k=KIND) == 0


async def test_changes_in_one_minute_share_one_timer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now().replace(second=5, microsecond=0)
    w = await world(client, ws)
    sid = w.shipment["id"]
    await issue_ci(client, ws, w)
    for i, name in enumerate(("One BV", "Two BV", "Three BV")):
        await change_consignee(client, ws, sid, name, t0 + timedelta(seconds=10 * i))
    pending = await rows(
        ws,
        "SELECT due_at, subject_type FROM timers WHERE kind = :k AND status = 'pending' "
        "AND subject_id = :s",
        k=KIND,
        s=uuid.UUID(sid),
    )
    assert len(pending) == 1
    assert pending[0][1] == "shipment"
    minute = t0.replace(second=0)
    assert pending[0][0] == minute + timedelta(minutes=1, seconds=30)
    # The next minute's change schedules a new one.
    await change_consignee(client, ws, sid, "Four BV", t0 + timedelta(minutes=1))
    assert (
        await scalar(
            ws,
            "SELECT count(*) FROM timers WHERE kind = :k AND status = 'pending'",
            k=KIND,
        )
        == 2
    )


async def test_a_failing_check_never_fails_the_write(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await issue_ci(client, ws, w)

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the check is down")

    monkeypatch.setattr(compose_staleness_hooks, "staleness_service", broken)
    await change_consignee(client, ws, sid, "Synthetic Receivers BV", t0)  # asserts a 200
    shipment = await get(client, ws, f"{API}/shipments/{sid}")
    assert shipment["consignee_text"].startswith("Synthetic Receivers BV")
    report = await fire(ws, t0 + timedelta(minutes=3))
    assert report.failed == 1
    assert (await doc(client, ws, ci["id"]))["out_of_date"] is False
    # The dispatcher retries it: once the check works again the flag is set.
    monkeypatch.undo()
    retry = t0 + timedelta(hours=2)
    assert (await fire(ws, retry)).failed == 0
    assert (await doc(client, ws, ci["id"]))["out_of_date"] is True


# ---------------------------------------------------------------- AC5


async def test_list_filter_and_detail_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await issue_ci(client, ws, w)
    before = await get(client, ws, f"{GENERATED}?shipment_id={sid}&out_of_date=true")
    assert before["items"] == []
    await change_consignee(client, ws, sid, "Synthetic Receivers BV", t0)
    await fire(ws, t0 + timedelta(minutes=3))

    flagged = await get(client, ws, f"{GENERATED}?shipment_id={sid}&out_of_date=true")
    assert [i["id"] for i in flagged["items"]] == [ci["id"]]
    item = flagged["items"][0]
    assert item["out_of_date"] is True
    assert item["changed_fields"] == sorted(item["changed_fields"])
    assert item["staleness_checked_at"] is not None
    detail = await doc(client, ws, ci["id"])
    assert detail["changed_fields"] == item["changed_fields"]
    assert detail["staleness_checked_at"] == item["staleness_checked_at"]
    current = await get(client, ws, f"{GENERATED}?shipment_id={sid}&out_of_date=false")
    assert ci["id"] not in [i["id"] for i in current["items"]]


# ---------------------------------------------------------------- AC6


async def _flag(ws: Workspace, generated_id: str) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE generated_documents SET out_of_date = true, "
                "changed_fields = ARRAY['master.consignee_lines.0'] WHERE id = :i"
            ),
            {"i": uuid.UUID(generated_id)},
        )


async def test_other_tenant_sees_nothing_and_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    ci = await issue_ci(client, ws, w)
    await _flag(ws, ci["id"])
    mine = await get(client, ws, f"{GENERATED}?out_of_date=true")
    assert ci["id"] in [i["id"] for i in mine["items"]]
    theirs = await get(client, other_ws, f"{GENERATED}?out_of_date=true")
    assert theirs["items"] == []
    r = await client.get(f"{GENERATED}/{ci['id']}", headers=other_ws.headers())
    assert r.status_code == 404


async def test_party_check_stays_in_its_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    t0 = clock.now()
    mine = await world(client, ws)
    ci = await issue_ci(client, ws, mine)
    theirs = await world(client, other_ws)
    other = await generate(client, other_ws, "CI", shipment_id=theirs.shipment["id"])
    # Their document is issued and holds our party's id (a collision a cross-tenant query would
    # follow) and prints a buyer with the very same name.
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE generated_documents SET status = 'issued', context = jsonb_set("
                "context, '{master,buyer,id}', to_jsonb(CAST(:pid AS text))) WHERE id = :i"
            ),
            {"i": uuid.UUID(other["id"]), "pid": mine.customer},
        )
    their_buyer = await get(client, other_ws, f"{API}/parties/{theirs.customer}")
    with clock.frozen_at(t0):
        await patch(
            client, ws, f"{API}/parties/{mine.customer}", {"legal_name": their_buyer["legal_name"]}
        )
    await fire(ws, t0 + timedelta(minutes=3))
    assert (await doc(client, ws, ci["id"]))["out_of_date"] is True
    untouched = await rows(
        other_ws,
        "SELECT out_of_date, staleness_checked_at FROM generated_documents WHERE id = :i",
        i=uuid.UUID(other["id"]),
    )
    assert untouched[0][0] is False
    assert untouched[0][1] is None


async def test_entity_limited_member_sees_only_its_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    default = next(
        e for e in (await get(client, ws, f"{API}/entities"))["items"] if e["is_default"]
    )
    dubai = (
        await post(
            client,
            ws,
            f"{API}/entities",
            {
                "code": "DXB",
                "legal_name": "Synthetic Trading FZE",
                "country": "AE",
                "base_currency": "AED",
                "registered_address": {
                    "line1": "Office 12, Free Zone Tower",
                    "city": "Dubai",
                    "country": "AE",
                },
            },
        )
    )["id"]
    in_a = await world(client, ws)
    ci_a = await issue_ci(client, ws, in_a)
    in_b_ws = InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=dubai
    )
    in_b = await world(client, in_b_ws)
    ci_b = await generate(client, in_b_ws, "CI", shipment_id=in_b.shipment["id"])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE generated_documents SET status = 'issued' WHERE id = :i"),
            {"i": uuid.UUID(ci_b["id"])},
        )
    await _flag(ws, ci_a["id"])
    await _flag(ws, ci_b["id"])

    member = await ws.add_member(Role.ADMIN)
    mid = await member_id(client, ws, member)
    limited = await client.put(
        f"{API}/workspace/members/{mid}/entities",
        json={"entity_ids": [default["id"]]},
        headers=ws.headers(),
    )
    assert limited.status_code == 200, limited.text
    seen = await get(client, ws, f"{GENERATED}?out_of_date=true")
    assert {ci_a["id"], ci_b["id"]} <= {i["id"] for i in seen["items"]}
    r = await client.get(f"{GENERATED}?out_of_date=true", headers=member)
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert ci_a["id"] in ids
    assert ci_b["id"] not in ids


async def test_list_needs_trade_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    role = await create_role(
        client,
        ws,
        {"name": "Master data only", "permissions": ["tenant:read", "master:read"]},
    )
    member = await ws.add_member(Role.SALES)
    assert (
        await assign(client, ws, await member_id(client, ws, member), str(role["id"]))
    ).status_code == 200
    r = await client.get(f"{GENERATED}?out_of_date=true", headers=member)
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------- our company


async def test_a_company_bank_account_change_flags_recent_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now()
    account = await post(
        client,
        ws,
        f"{API}/bank-accounts",
        {
            "label": "USD EEFC",
            "kind": "eefc",
            "currency": "USD",
            "country": "IN",
            "account_holder": "Synthetic Exports Pvt Ltd",
            "bank_name": "Synthetic Bank Ltd",
            "account_number": IN_ACCOUNT,
            "swift_bic": IN_SWIFT,
        },
    )
    w = await world(client, ws)
    ci = await issue_ci(client, ws, w)
    assert ci["out_of_date"] is False
    with clock.frozen_at(t0):
        await patch(
            client,
            ws,
            f"{API}/bank-accounts/{account['id']}",
            {"bank_name": "Renamed Synthetic Bank"},
        )
    await fire(ws, t0 + timedelta(minutes=3))
    flagged = await doc(client, ws, ci["id"])
    assert flagged["out_of_date"] is True
    assert any(p.startswith("master.bank") for p in flagged["changed_fields"])


async def test_a_company_profile_edit_flags_recent_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t0 = clock.now()
    w = await world(client, ws)
    ci = await issue_ci(client, ws, w)
    with clock.frozen_at(t0):
        r = await client.patch(
            f"{API}/workspace",
            json={"legal_name": "Synthetic Exports Profile Edit Private Limited"},
            headers=ws.headers(),
        )
        assert r.status_code == 200, r.text
    await fire(ws, t0 + timedelta(minutes=3))
    flagged = await doc(client, ws, ci["id"])
    assert flagged["out_of_date"] is True
    assert any(p.startswith("master.seller") for p in flagged["changed_fields"])
