"""Forward contracts over HTTP (ADR 0373, FX-02): booking with a numbered reference and
idempotency, validation codes, cancellation with the gain or loss on the balance, the maturity
timer and its finance task, list filters and cursor paging, notes-only edits with If-Match,
archiving, tenant isolation (RLS on all three tables) and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.fx_contract import FxContract, FxContractRollover, FxContractUtilisation
from app.models.outbox import Timer
from app.models.task import Task
from app.repositories.unit_of_work import UnitOfWork
from app.services.fx_contract_service import handle_fx_contract_maturity
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, if_match, ok

FWD = f"{API}/fx-contracts"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _body(**kw: Any) -> dict[str, Any]:
    return {
        "bank_name": "Synthetic Bank",
        "base": "USD",
        "quote": "INR",
        "amount": "100000",
        "rate": "84.25",
        "booked_on": "2026-12-01",
        "maturity_date": "2027-03-31",
        **kw,
    }


async def book(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    return ok(await client.post(FWD, json=_body(**kw), headers=headers or ws.headers()), code)


async def cancel(
    client: httpx.AsyncClient,
    ws: Workspace,
    c: dict[str, Any],
    spot: str = "85.10",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{FWD}/{c['id']}/cancel",
        json={"reason": "Order cancelled", "spot_rate": spot},
        headers=if_match(headers or ws.headers(), c["version"]),
    )


# ---------------------------------------------------------------- AC1


async def test_ac1_book_forward(client: httpx.AsyncClient, ws: Workspace) -> None:
    headers = {**ws.headers(), "Idempotency-Key": f"k1-{uuid.uuid4().hex[:8]}"}
    r = await client.post(FWD, json=_body(bank_ref="DEAL-77"), headers=headers)
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["ref"] == "FWD/26-27/0001"
    assert (made["status"], made["status_label"]) == ("booked", "Booked")
    assert made["balance_amount"] == "100000.0000"
    assert made["utilised_amount"] == "0.0000"
    assert made["gain_loss"] == "0.0000"
    assert (made["amount"], made["rate"]) == ("100000.0000", "84.250000")
    assert (made["base"], made["quote"], made["bank_ref"]) == ("USD", "INR", "DEAL-77")
    assert (made["booked_on"], made["maturity_date"]) == ("2026-12-01", "2027-03-31")
    assert made["utilisations"] == []
    assert made["rollovers"] == []
    assert made["amounts_visible"] is True
    assert made["cancelled_on"] is None
    assert made["cancel_reason"] is None
    assert made["version"] == 1

    again = ok(await client.post(FWD, json=_body(bank_ref="DEAL-77"), headers=headers), 201)
    assert again["id"] == made["id"]
    assert again["ref"] == made["ref"]
    listed = ok(await client.get(FWD, headers=ws.headers()))
    assert [c["id"] for c in listed["items"]] == [made["id"]]

    got = await client.get(f"{FWD}/{made['id']}", headers=ws.headers())
    assert ok(got)["ref"] == made["ref"]
    assert got.headers["ETag"] == 'W/"1"'

    # The maturity timer: the day after maturity, deduped per contract.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timers = list(
            (await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(made["id"]))))
            .scalars()
            .all()
        )
    assert [(t.kind, t.dedupe_key, t.due_at) for t in timers] == [
        (
            "fx_contract.maturity",
            f"fx_contract:{made['id']}:maturity",
            datetime(2027, 4, 1, tzinfo=UTC),
        )
    ]


async def test_ac1_booked_on_defaults_to_today_and_the_frontend_ref_is_the_banks_deal_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = _body(ref="BANK-DEAL-1")
    del body["booked_on"]
    made = ok(await client.post(FWD, json=body, headers=ws.headers()), 201)
    assert made["booked_on"] == "2026-12-01"
    assert made["bank_ref"] == "BANK-DEAL-1"
    assert made["ref"].startswith("FWD/")
    second = await book(client, ws)
    assert second["ref"] != made["ref"]


async def test_ac1_events_carry_no_amounts_and_audit_does(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws, amount="123456.78")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert [e.type for e in events] == ["fx_contract.booked"]
    assert "123456" not in str(events[0].payload)
    assert events[0].payload["ref"] == made["ref"]
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "fx_contract", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert any("123,456.78" in (h.get("summary") or "") for h in history["items"])


async def test_ac1_a_forward_is_a_record_with_comments_and_search(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws, bank_ref="DEAL-4711")
    comment = ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "fx_contract",
                "subject_id": made["id"],
                "body": "Deal confirmed",
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert comment["subject_type"] == "fx_contract"
    found = ok(
        await client.get(
            f"{API}/search", params={"q": "DEAL-4711", "types": "fx_contract"}, headers=ws.headers()
        )
    )
    assert [h["subject_id"] for h in found["items"]] == [made["id"]]
    assert found["items"][0]["subject"]["label"] == made["ref"]
    ops = await ws.add_member(Role.OPERATIONS)
    hidden = ok(await client.get(f"{API}/search", params={"q": "DEAL-4711"}, headers=ops))
    assert hidden["items"] == []


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"maturity_date": "2026-11-30"}, "fx_contract_dates"),
        ({"base": "INR"}, "fx_contract_currencies"),
        ({"quote": "usd", "base": "USD"}, "fx_contract_currencies"),
        ({"base": "ABC"}, "fx_contract_currencies"),
        ({"quote": "XAU"}, "fx_contract_currencies"),
        ({"base": "JPY", "quote": "USD", "amount": "1000.5", "rate": "0.0067"}, "amount_precision"),
    ],
)
async def test_ac2_invalid_dates_and_currencies(
    client: httpx.AsyncClient, ws: Workspace, change: dict[str, str], code: str
) -> None:
    r = await book(client, ws, code=422, **change)
    assert r["details"]["code"] == code


@pytest.mark.parametrize(
    "change",
    [{"amount": "0"}, {"amount": "-5"}, {"rate": "0"}, {"rate": "-84.25"}],
)
async def test_ac2_amount_and_rate_must_be_positive(
    client: httpx.AsyncClient, ws: Workspace, change: dict[str, str]
) -> None:
    r = await book(client, ws, code=422, **change)
    field = next(iter(change))
    assert any(e["loc"][-1] == field for e in r["errors"])
    assert ok(await client.get(FWD, headers=ws.headers()))["items"] == []


async def test_ac2_same_day_maturity_and_a_jpy_base_are_fine(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    same_day = await book(client, ws, maturity_date="2026-12-01")
    assert same_day["status"] == "booked"
    jpy = await book(client, ws, base="JPY", quote="USD", amount="15000000", rate="0.0067")
    assert (jpy["balance_amount"], jpy["rate"]) == ("15000000.0000", "0.006700")


# ---------------------------------------------------------------- AC3


async def test_ac3_cancel_with_spot_rate(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await book(client, ws)
    r = await cancel(client, ws, made, spot="85.10")
    done = ok(r)
    assert done["status"] == "cancelled"
    assert done["status_label"] == "Cancelled"
    assert done["gain_loss"] == "-85000.0000"
    assert done["cancel_reason"] == "Order cancelled"
    assert done["cancelled_on"] == "2026-12-01"
    assert done["cancel_spot_rate"] == "85.100000"
    assert done["version"] == made["version"] + 1
    assert r.headers["ETag"] == f'W/"{done["version"]}"'

    again = await cancel(client, ws, done)
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "fx_contract_closed"
    stale = await cancel(client, ws, made)
    assert stale.json()["details"]["code"] == "fx_contract_closed"

    # Nothing is left to mature.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        statuses = (
            await s.execute(select(Timer.status).where(Timer.subject_id == uuid.UUID(made["id"])))
        ).scalars()
        assert list(statuses) == ["cancelled"]


async def test_ac3_a_gain_in_kwd_rounds_to_three_decimals(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws, quote="KWD", amount="12345.67", rate="0.307125")
    r = await client.post(
        f"{FWD}/{made['id']}/cancel",
        json={"reason": "Buyer paid early", "spot_rate": "0.306", "cancelled_on": "2027-01-15"},
        headers=if_match(ws.headers(), made["version"]),
    )
    done = ok(r)
    # (0.307125 - 0.306) x 12,345.67 = 13.88887875 -> KWD 13.889
    assert done["gain_loss"] == "13.8890"
    assert done["cancelled_on"] == "2027-01-15"


async def test_ac3_cancel_needs_a_reason_a_spot_rate_and_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws)
    url = f"{FWD}/{made['id']}/cancel"
    r = await client.post(url, json={"reason": "x", "spot_rate": "85"}, headers=ws.headers())
    assert r.status_code == 428
    for body in ({"spot_rate": "85"}, {"reason": "x"}, {"reason": "x", "spot_rate": "0"}):
        r = await client.post(url, json=body, headers=if_match(ws.headers(), 1))
        assert r.status_code == 422, body
    r = await client.post(
        url,
        json={"reason": "x", "spot_rate": "85", "cancelled_on": "2026-11-01"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.json()["details"]["code"] == "fx_contract_cancel_date"


# ---------------------------------------------------------------- AC4


async def _tasks(ws: Workspace, contract_id: str) -> list[Task]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(select(Task).where(Task.record_id == uuid.UUID(contract_id)))
        return list(rows.scalars().all())


async def test_ac4_maturity_timer_expires_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await book(client, ws)
    service = TimerDispatchService(ws.sessions)
    before = datetime(2027, 3, 31, 23, 0, tzinfo=UTC)
    with clock.frozen_at(before):
        assert (await service.fire_due(ctx(ws), now=before)).fired == 0
    at = datetime(2027, 4, 1, 0, 5, tzinfo=UTC)
    with clock.frozen_at(at):
        assert (await service.fire_due(ctx(ws), now=at)).fired == 1
        assert (await service.fire_due(ctx(ws), now=at)).fired == 0

    expired = ok(await client.get(f"{FWD}/{made['id']}", headers=ws.headers()))
    assert (expired["status"], expired["status_label"]) == ("expired", "Expired")
    assert expired["version"] == made["version"] + 1
    assert expired["balance_amount"] == "100000.0000"
    tasks = await _tasks(ws, made["id"])
    assert len(tasks) == 1
    task = tasks[0]
    assert task.record_type == "fx_contract"
    assert (
        task.title == f"Forward {made['ref']} matured with a balance: utilise, roll over or cancel"
    )
    assert task.dedupe_key == f"fx_contract:{made['id']}:maturity"

    # The timer delivered again (at-least-once): nothing more changes.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timer = (
            await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(made["id"])))
        ).scalar_one()
        job = TimerJob(
            id=timer.id,
            kind=timer.kind,
            subject_type=timer.subject_type,
            subject_id=timer.subject_id,
            due_at=timer.due_at,
            payload=dict(timer.payload),
            dedupe_key=timer.dedupe_key,
        )
        with clock.frozen_at(at):
            await handle_fx_contract_maturity(ctx(ws), UnitOfWork(s), job)
    again = ok(await client.get(f"{FWD}/{made['id']}", headers=ws.headers()))
    assert (again["status"], again["version"]) == ("expired", expired["version"])
    assert len(await _tasks(ws, made["id"])) == 1
    async with tenant_session(ctx(ws), ws.sessions) as s:
        expiries = (
            await s.execute(
                select(func.count()).where(
                    DomainEvent.subject_id == uuid.UUID(made["id"]),
                    DomainEvent.type == "fx_contract.expired",
                )
            )
        ).scalar_one()
    assert expiries == 1

    # Finance finds the task on the contract; an expired contract is closed.
    finance = await ws.add_member(Role.FINANCE)
    listed = ok(
        await client.get(
            f"{API}/tasks",
            params={"subject_type": "fx_contract", "subject_id": made["id"]},
            headers=finance,
        )
    )
    assert [t["id"] for t in listed["items"]] == [str(task.id)]
    r = await cancel(client, ws, again)
    assert r.json()["details"]["code"] == "fx_contract_closed"


async def test_ac4_a_cancelled_contract_never_expires(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws)
    ok(await cancel(client, ws, made))
    at = datetime(2027, 4, 2, tzinfo=UTC)
    with clock.frozen_at(at):
        await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)
    got = ok(await client.get(f"{FWD}/{made['id']}", headers=ws.headers()))
    assert got["status"] == "cancelled"
    assert await _tasks(ws, made["id"]) == []


# ---------------------------------------------------------------- AC5


async def test_ac5_list_filters_and_paging(client: httpx.AsyncClient, ws: Workspace) -> None:
    oldest = await book(client, ws, booked_on="2026-10-01", maturity_date="2027-01-31")
    middle = await book(client, ws, booked_on="2026-11-01", maturity_date="2027-02-28")
    eur = await book(client, ws, base="EUR", booked_on="2026-11-15", maturity_date="2027-06-30")
    newest = await book(client, ws, booked_on="2026-12-01", maturity_date="2027-03-31")
    ok(await cancel(client, ws, middle))

    everything = ok(await client.get(FWD, headers=ws.headers()))
    assert [c["id"] for c in everything["items"]] == [
        newest["id"],
        eur["id"],
        middle["id"],
        oldest["id"],
    ]
    cancelled = ok(await client.get(FWD, params={"status": "cancelled"}, headers=ws.headers()))
    assert [c["id"] for c in cancelled["items"]] == [middle["id"]]
    booked = ok(await client.get(FWD, params={"status": "booked"}, headers=ws.headers()))
    assert {c["id"] for c in booked["items"]} == {newest["id"], eur["id"], oldest["id"]}
    both = ok(
        await client.get(
            FWD, params=[("status", "booked"), ("status", "cancelled")], headers=ws.headers()
        )
    )
    assert len(both["items"]) == 4
    eurs = ok(await client.get(FWD, params={"base": "EUR"}, headers=ws.headers()))
    assert [c["id"] for c in eurs["items"]] == [eur["id"]]
    soon = ok(await client.get(FWD, params={"maturity_before": "2027-03-01"}, headers=ws.headers()))
    assert [c["id"] for c in soon["items"]] == [middle["id"], oldest["id"]]

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        page = ok(await client.get(FWD, params=params, headers=ws.headers()))
        seen += [c["id"] for c in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [c["id"] for c in everything["items"]]

    # Archived contracts are left out unless an admin asks for them.
    r = await client.delete(f"{FWD}/{oldest['id']}", headers=if_match(ws.headers(), 1))
    assert r.status_code == 204, r.text
    live = ok(await client.get(FWD, headers=ws.headers()))
    assert oldest["id"] not in {c["id"] for c in live["items"]}
    with_archived = ok(
        await client.get(FWD, params={"include_archived": "true"}, headers=ws.headers())
    )
    archived = [c for c in with_archived["items"] if c["id"] == oldest["id"]]
    assert archived
    assert archived[0]["archived_at"] is not None
    finance = await ws.add_member(Role.FINANCE)
    r = await client.get(FWD, params={"include_archived": "true"}, headers=finance)
    assert r.status_code == 403
    assert (
        await client.get(FWD, params={"status": "nope"}, headers=ws.headers())
    ).status_code == 422


async def test_ac5_archive_only_a_booked_contract_with_nothing_utilised(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws)
    used = await book(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(
            FxContractUtilisation(
                tenant_id=ws.tenant_id,
                fx_contract_id=uuid.UUID(used["id"]),
                reference="IRM-1",
                amount=Decimal("1000"),
                utilised_on=date(2026, 12, 1),
                spot_rate=Decimal("84.5"),
                gain_loss=Decimal("-250"),
            )
        )
    r = await client.delete(f"{FWD}/{used['id']}", headers=if_match(ws.headers(), 1))
    assert (r.status_code, r.json()["details"]["code"]) == (409, "fx_contract_in_use")
    shown = ok(await client.get(f"{FWD}/{used['id']}", headers=ws.headers()))
    assert [
        (u["reference"], u["amount"], u["spot_rate"], u["gain_loss"]) for u in shown["utilisations"]
    ] == [("IRM-1", "1000.0000", "84.500000", "-250.0000")]

    cancelled = ok(await cancel(client, ws, made))
    r = await client.delete(
        f"{FWD}/{made['id']}", headers=if_match(ws.headers(), cancelled["version"])
    )
    assert r.json()["details"]["code"] == "fx_contract_in_use"

    fresh = await book(client, ws)
    r = await client.delete(f"{FWD}/{fresh['id']}", headers=if_match(ws.headers(), 9))
    assert r.status_code == 412
    assert (await client.delete(f"{FWD}/{fresh['id']}", headers=ws.headers())).status_code == 428
    r = await client.delete(f"{FWD}/{fresh['id']}", headers=if_match(ws.headers(), 1))
    assert r.status_code == 204
    gone = ok(await client.get(f"{FWD}/{fresh['id']}", headers=ws.headers()))
    assert gone["archived_at"] is not None
    r = await client.patch(
        f"{FWD}/{fresh['id']}", json={"notes": "x"}, headers=if_match(ws.headers(), gone["version"])
    )
    assert r.json()["details"]["code"] == "subject_archived"


# ---------------------------------------------------------------- AC6


async def test_ac6_patch_notes_and_bank_fields_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await book(client, ws)
    url = f"{FWD}/{made['id']}"
    bank = ok(
        await client.post(
            f"{API}/parties",
            json={"legal_name": "Synthetic Bank Ltd", "roles": ["bank"], "country": "IN"},
            headers=ws.headers(),
        ),
        201,
    )
    r = await client.patch(
        url,
        json={"notes": "Confirmation filed", "bank_ref": "FX-123", "bank_party_id": bank["id"]},
        headers=if_match(ws.headers(), 1),
    )
    edited = ok(r)
    assert (edited["notes"], edited["bank_ref"], edited["bank_party_id"]) == (
        "Confirmation filed",
        "FX-123",
        bank["id"],
    )
    assert edited["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'

    for body in ({"amount": "5"}, {"rate": "80"}, {"maturity_date": "2027-06-30"}, {"status": "x"}):
        r = await client.patch(url, json=body, headers=if_match(ws.headers(), 2))
        assert r.status_code == 422, body
    r = await client.patch(
        url, json={"bank_party_id": str(uuid.uuid4())}, headers=if_match(ws.headers(), 2)
    )
    assert r.json()["details"]["code"] == "bank_party_not_found"
    r = await client.patch(url, json={"notes": "late"}, headers=if_match(ws.headers(), 1))
    assert r.status_code == 412
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428

    unchanged = ok(
        await client.patch(
            url, json={"notes": "Confirmation filed"}, headers=if_match(ws.headers(), 2)
        )
    )
    assert unchanged["version"] == 2
    cleared = ok(await client.patch(url, json={"notes": None}, headers=if_match(ws.headers(), 2)))
    assert (cleared["notes"], cleared["version"]) == (None, 3)
    assert cleared["amount"] == "100000.0000"

    done = ok(await cancel(client, ws, cleared))
    r = await client.patch(
        url, json={"notes": "after"}, headers=if_match(ws.headers(), done["version"])
    )
    assert (r.status_code, r.json()["details"]["code"]) == (409, "fx_contract_closed")


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await book(client, ws)
    url = f"{FWD}/{made['id']}"
    other = other_ws.headers()
    assert (await client.get(url, headers=other)).status_code == 404
    assert (
        await client.patch(url, json={"notes": "x"}, headers=if_match(other, 1))
    ).status_code == 404
    assert (await cancel(client, other_ws, made)).status_code == 404
    assert (await client.delete(url, headers=if_match(other, 1))).status_code == 404
    assert ok(await client.get(FWD, headers=other))["items"] == []
    # Each workspace numbers its own forwards.
    theirs = await book(client, other_ws)
    assert theirs["ref"] == "FWD/2026/0001"
    assert ok(await client.get(f"{FWD}/{made['id']}", headers=ws.headers()))["status"] == "booked"


async def test_ac7_rls_on_all_three_tables(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await book(client, ws)
    contract_id = uuid.UUID(made["id"])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(
            FxContractUtilisation(
                tenant_id=ws.tenant_id,
                fx_contract_id=contract_id,
                amount=Decimal("10"),
                utilised_on=date(2026, 12, 1),
                spot_rate=Decimal("84"),
                gain_loss=Decimal("2.5"),
            )
        )
        s.add(
            FxContractRollover(
                tenant_id=ws.tenant_id,
                fx_contract_id=contract_id,
                from_maturity=date(2027, 3, 31),
                to_maturity=date(2027, 6, 30),
                from_rate=Decimal("84.25"),
                to_rate=Decimal("84.9"),
                rolled_on=date(2027, 3, 25),
                amount=Decimal("90"),
            )
        )
    shown = ok(await client.get(f"{FWD}/{made['id']}", headers=ws.headers()))
    assert len(shown["utilisations"]) == 1
    assert len(shown["rollovers"]) == 1
    assert shown["rollovers"][0]["to_rate"] == "84.900000"

    for model in (FxContract, FxContractUtilisation, FxContractRollover):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() >= 1
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0

    # Writing a row for another workspace is refused by the policy's WITH CHECK.
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            s.add(
                FxContractRollover(
                    tenant_id=ws.tenant_id,
                    fx_contract_id=contract_id,
                    from_maturity=date(2027, 3, 31),
                    to_maturity=date(2027, 6, 30),
                    from_rate=Decimal("84.25"),
                    to_rate=Decimal("84.9"),
                    rolled_on=date(2027, 3, 25),
                    amount=Decimal("90"),
                )
            )


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await book(client, ws)
    url = f"{FWD}/{made['id']}"
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER):
        headers = await ws.add_member(role)
        assert (await client.get(FWD, headers=headers)).status_code == 403, role
        assert (await client.get(url, headers=headers)).status_code == 403, role
        assert (await client.post(FWD, json=_body(), headers=headers)).status_code == 403, role

    # Admins read finance but don't write it.
    admin = await ws.add_member(Role.ADMIN)
    assert ok(await client.get(url, headers=admin))["amounts_visible"] is True
    assert (await client.post(FWD, json=_body(), headers=admin)).status_code == 403
    r = await client.patch(url, json={"notes": "x"}, headers=if_match(admin, 1))
    assert r.status_code == 403
    assert (await cancel(client, ws, made, headers=admin)).status_code == 403
    assert (await client.delete(url, headers=if_match(admin, 1))).status_code == 403

    finance = await ws.add_member(Role.FINANCE)
    theirs = await book(client, ws, headers=finance)
    assert theirs["status"] == "booked"
    assert ok(await cancel(client, ws, theirs, headers=finance))["status"] == "cancelled"
