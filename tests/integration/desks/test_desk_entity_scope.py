"""Desk cases for a member limited to some legal entities (#602, ADR 0130): a case takes its
record's entity; `/desk-cases`, `/desks` and `/desks/{desk}/turns` show only the member's
entities' cases, counts, spend and turns; another entity's case is 404 and unchanged; a limited
writer still wakes linked cases of other entities; next steps of another entity's record are 404.
Two entities of one workspace, synthetic data."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import Role
from app.db.entities import set_entity_scope
from app.db.session import tenant_session
from app.models.desk import DeskCase, DeskCaseLink
from app.repositories.desk import DeskRepositories
from app.services.desk_events import open_case
from tests.ai_switches import turn_off
from tests.desk_support import ProbeDesk
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system, wakes
from tests.integration.desks.test_desks_overview_api import (
    add_case,
    add_turn,
    logistics,
    overview,
)

API = "/api/v1"
URL = f"{API}/desk-cases"
ENTITIES = f"{API}/entities"


def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


async def _restricted(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> dict[str, str]:
    """A new admin limited to one entity."""
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return headers


@dataclass(frozen=True)
class Setup:
    a: str  # the default entity
    b: str
    member_a: dict[str, str]
    member_b: dict[str, str]


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> Setup:
    entities = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = ok(
        await client.post(
            ENTITIES,
            json={
                "code": "GUJ",
                "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=ws.headers(),
        ),
        201,
    )["id"]
    return Setup(a, b, await _restricted(client, ws, a), await _restricted(client, ws, b))


async def _shipment(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> str:
    """A shipment created over HTTP by the owner working in `entity_id`."""
    owner = _in(ws, entity_id)
    party = ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Rhein Chemie Synthetic GmbH {uuid.uuid4().hex[:6]}",
                "roles": ["customer"],
                "country": "DE",
            },
            headers=owner.headers(),
        ),
        201,
    )
    body = {
        "customer_id": party["id"],
        "destination_country": "DE",
        "incoterm": "FOB",
        "payment_method": "open_account",
    }
    created = ok(await client.post(f"{API}/shipments", json=body, headers=owner.headers()), 201)
    return str(created["id"])


async def _case_row(ws: Workspace, case_id: uuid.UUID) -> DeskCase:
    async with tenant_session(system(ws), ws.sessions) as s:
        row = (await s.execute(select(DeskCase).where(DeskCase.id == case_id))).scalar_one()
        s.expunge(row)
        return row


async def test_a_case_takes_its_records_entity(
    client: httpx.AsyncClient, ws: Workspace, registered: ProbeDesk
) -> None:
    setup = await _setup(client, ws)
    shipment_id = await _shipment(client, ws, setup.b)
    case = await case_of(ws, uuid.UUID(shipment_id))
    assert case is not None
    assert str(case.entity_id) == setup.b
    # A case on a record that doesn't exist (no entity to take) gets the workspace default.
    orphan = await add_case(ws)
    assert str((await _case_row(ws, orphan)).entity_id) == setup.a


async def test_open_case_takes_the_records_entity_without_a_chosen_entity(
    client: httpx.AsyncClient, ws: Workspace, probe: ProbeDesk
) -> None:
    """No desk registered, so creating the shipment opens nothing; the case is then opened from
    a system session with no chosen entity, where the trigger alone would store the default."""
    setup = await _setup(client, ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.DOCUMENTATION_DESK)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.LOGISTICS_DESK)
    shipment_id = uuid.UUID(await _shipment(client, ws, setup.b))
    assert await case_of(ws, shipment_id) is None
    async with tenant_session(system(ws), ws.sessions) as s:
        case, created = await open_case(
            DeskRepositories.on(s), system(ws), probe, shipment_id, now=clock.now()
        )
    assert created
    assert str((await _case_row(ws, case.id)).entity_id) == setup.b
    # The lookup sees across entities: a session limited to A still finds B's record.
    async with tenant_session(system(ws), ws.sessions) as s:
        set_entity_scope(s.sync_session, [uuid.UUID(setup.a)])
        cases = DeskRepositories.on(s).cases
        assert str(await cases.entity_of("shipment", shipment_id)) == setup.b
        assert await cases.entity_of("shipment", uuid.uuid4()) is None
        assert await cases.entity_of("not_a_kind", shipment_id) is None


async def test_a_member_limited_to_one_entity_sees_only_its_cases_counts_and_turns(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    setup = await _setup(client, ws)
    now = clock.now()
    c1 = await add_case(ws, entity_id=uuid.UUID(setup.a))
    c2 = await add_case(ws, entity_id=uuid.UUID(setup.b))
    t1 = await add_turn(ws, c1, now, cost="0.04")
    t2 = await add_turn(ws, c2, now, cost="0.07")

    async def seen(headers: dict[str, str]) -> tuple[set[str], int, Decimal, set[str]]:
        items = ok(await client.get(URL, headers=headers))["items"]
        row = logistics(await overview(client, headers))
        assert row["key"] == "logistics"
        turns = ok(await client.get(f"{API}/desks/logistics/turns", headers=headers))["items"]
        return (
            {i["id"] for i in items},
            row["open_cases"],
            Decimal(row["spent_usd_month"]),
            {t["id"] for t in turns},
        )

    assert await seen(setup.member_a) == ({str(c1)}, 1, Decimal("0.04"), {str(t1)})
    assert await seen(setup.member_b) == ({str(c2)}, 1, Decimal("0.07"), {str(t2)})
    assert await seen(ws.headers()) == (
        {str(c1), str(c2)},
        2,
        Decimal("0.11"),
        {str(t1), str(t2)},
    )


async def test_another_entitys_case_is_404_for_a_limited_member(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    setup = await _setup(client, ws)
    active = await add_case(ws, entity_id=uuid.UUID(setup.b))
    paused = await add_case(ws, entity_id=uuid.UUID(setup.b), status="paused")
    await add_turn(ws, active, clock.now())
    before = {c: await _case_row(ws, c) for c in (active, paused)}

    member = setup.member_a
    calls = [
        client.get(f"{URL}/{active}", headers=member),
        client.get(f"{URL}/{active}/turns", headers=member),
        client.post(f"{URL}/{active}/pause", json={}, headers=member),
        client.post(f"{URL}/{paused}/resume", headers=member),
        client.post(f"{URL}/{active}/wake", headers=member),
    ]
    for call in calls:
        r = await call
        assert r.status_code == 404, r.text
    for case_id, row in before.items():
        after = await _case_row(ws, case_id)
        assert (after.version, after.status) == (row.version, row.status)
    assert await wakes(ws, active) == []
    # The member of entity B and the owner still reach it.
    for headers in (setup.member_b, ws.headers()):
        assert ok(await client.get(f"{URL}/{active}", headers=headers))["id"] == str(active)


async def test_a_limited_writer_still_wakes_cases_in_other_entities(
    client: httpx.AsyncClient, ws: Workspace, registered: ProbeDesk
) -> None:
    setup = await _setup(client, ws)
    shipment_id = await _shipment(client, ws, setup.a)
    case_b = await add_case(ws, entity_id=uuid.UUID(setup.b))
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            DeskCaseLink(
                tenant_id=ws.tenant_id,
                case_id=case_b,
                subject_type="shipment",
                subject_id=uuid.UUID(shipment_id),
                role="linked",
            )
        )
    assert await wakes(ws, case_b) == []

    url = f"{API}/shipments/{shipment_id}"
    version = ok(await client.get(url, headers=setup.member_a))["version"]
    ok(
        await client.patch(
            url,
            json={"notes": "A limited member edited this"},
            headers={**setup.member_a, "If-Match": f'W/"{version}"'},
        )
    )
    assert len(await wakes(ws, case_b)) == 1


async def test_next_steps_of_another_entitys_record_is_404(
    client: httpx.AsyncClient, ws: Workspace, registered: ProbeDesk
) -> None:
    setup = await _setup(client, ws)
    shipment_id = await _shipment(client, ws, setup.b)
    url = f"{API}/shipments/{shipment_id}/next-steps"
    assert (await client.get(url, headers=setup.member_a)).status_code == 404
    assert (await client.get(url, headers=setup.member_b)).status_code == 200
