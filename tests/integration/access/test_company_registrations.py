"""Company profile, brand images and registrations with expiry reminders (ADR 0078)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.outbox import Timer
from app.models.task import Task
from app.services.timer_dispatch_service import TimerDispatchService
from tests.access_support import AD_CODE, DE_EORI, DE_VAT, GSTIN, IEC, jpeg, png
from tests.integration.access.conftest import API, add_member, if_match
from tests.integration.conftest import Workspace, WorkspaceFactory

REG = f"{API}/registrations"
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


async def post(client: httpx.AsyncClient, ws: Workspace, body: dict[str, object]) -> httpx.Response:
    return await client.post(REG, json=body, headers=ws.headers())


# ---------------------------------------------------------------- profile and brand


async def test_company_profile_with_signatories(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await add_member(client, ws, Role.FINANCE)
    body = {
        "legal_name": "Synthetic Exports Private Limited",
        "trade_name": "SynthEx",
        "registered_address": {
            "line1": "Plot 12, GIDC Estate", "city": "Vapi", "postal_code": "396195",
            "country": "in",
        },
        "signatories": [
            {"name": "Asha Rao", "designation": "Director", "is_default": True,
             "membership_id": finance.membership_id},
            {"name": "Vik Shah", "designation": "Partner"},
        ],
    }  # fmt: skip
    r = await client.patch(f"{API}/workspace", json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    read = r.json()
    assert read["legal_name"] == "Synthetic Exports Private Limited"
    assert read["registered_address"]["country"] == "IN"
    assert [s["name"] for s in read["signatories"]] == ["Asha Rao", "Vik Shah"]
    assert all(uuid.UUID(s["id"]) for s in read["signatories"])
    assert read["signatories"][0]["has_signature"] is False
    await client.put(
        f"{API}/me/signature", files={"file": ("s.png", png(200, 60), "image/png")},
        headers=finance.headers,
    )  # fmt: skip
    read = (await client.get(f"{API}/workspace", headers=ws.headers())).json()
    assert read["signatories"][0]["has_signature"] is True
    stranger = {**body["signatories"][0], "membership_id": str(uuid.uuid4())}  # type: ignore[index]
    bad = await client.patch(
        f"{API}/workspace", json={"signatories": [stranger]}, headers=ws.headers()
    )
    assert bad.status_code == 422


async def test_logo_and_letterhead(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (await client.get(f"{API}/workspace/brand", headers=ws.headers())).json() == {
        "logo": None,
        "letterhead": None,
    }
    logo = await client.put(
        f"{API}/workspace/logo", files={"file": ("l.png", png(240, 80), "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert logo.status_code == 200, logo.text
    head = await client.put(
        f"{API}/workspace/letterhead", files={"file": ("h.jpg", jpeg(1200, 200), "image/jpeg")},
        headers=ws.headers(),
    )  # fmt: skip
    assert head.status_code == 200
    assert head.json()["mime_type"] == "image/jpeg"
    brand = (await client.get(f"{API}/workspace/brand", headers=ws.headers())).json()
    assert brand["logo"]["width"] == 240
    assert brand["letterhead"]["width"] == 1200
    tenant = (await client.get(f"{API}/workspace", headers=ws.headers())).json()
    assert tenant["has_logo"]
    assert tenant["has_letterhead"]
    small = await client.put(
        f"{API}/workspace/letterhead", files={"file": ("h.png", png(50, 50), "image/png")},
        headers=ws.headers(),
    )  # fmt: skip
    assert small.status_code == 422
    text = await client.put(
        f"{API}/workspace/logo", files={"file": ("l.png", b"<svg/>", "image/svg+xml")},
        headers=ws.headers(),
    )  # fmt: skip
    assert text.status_code == 415
    ops = await add_member(client, ws, Role.OPERATIONS)
    denied = await client.put(
        f"{API}/workspace/logo", files={"file": ("l.png", png(), "image/png")}, headers=ops.headers
    )
    assert denied.status_code == 403


# ---------------------------------------------------------------- registrations


async def test_indian_registrations_are_validated_by_the_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    types = (await client.get(f"{API}/registration-types", headers=ws.headers())).json()
    assert types["pack"] == "IN"
    assert "AD_CODE" in [t["code"] for t in types["types"]]
    iec = await post(client, ws, {"type_code": "iec", "number": IEC.lower()})
    assert iec.status_code == 201, iec.text
    assert iec.json()["number"] == IEC
    assert iec.json()["print_on_documents"] is True
    assert iec.headers["etag"] == 'W/"1"'
    gst = await post(client, ws, {"type_code": "GSTIN", "number": GSTIN, "scope": "Gujarat"})
    assert gst.status_code == 201
    bad = await post(client, ws, {"type_code": "GSTIN", "number": "27AAPFU0939F1ZX"})
    assert bad.status_code == 422
    assert bad.json()["details"]["code"] == "registration_invalid"
    unknown = await post(client, ws, {"type_code": "VAT", "number": DE_VAT})
    assert unknown.status_code == 422
    assert "AD_CODE" in unknown.json()["details"]["allowed"]
    for n in (AD_CODE, "98765432109876"):
        ad = await post(client, ws, {"type_code": "AD_CODE", "number": n, "scope": "INNSA1"})
        assert ad.status_code == 201
        assert ad.json()["print_on_documents"] is False
    dup = await post(client, ws, {"type_code": "AD_CODE", "number": AD_CODE})
    assert dup.status_code == 409
    assert dup.json()["details"]["code"] == "registration_duplicate"
    second_iec = await post(client, ws, {"type_code": "IEC", "number": "0123456789"})
    assert second_iec.status_code == 409
    assert second_iec.json()["details"]["code"] == "registration_single"
    lut = await post(client, ws, {"type_code": "LUT", "number": "AD2703190001234"})
    assert lut.status_code == 422
    assert lut.json()["details"]["code"] == "registration_expiry_required"
    listed = (await client.get(REG, headers=ws.headers(), params={"type_code": "ad_code"})).json()
    assert len(listed["items"]) == 2


async def test_a_non_indian_workspace_uses_its_own_pack(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    vat = await post(client, other_ws, {"type_code": "VAT", "number": "de 987 654 328"})
    assert vat.status_code == 201
    assert vat.json()["number"] == DE_VAT
    assert vat.json()["country"] == "DE"
    eori = await post(client, other_ws, {"type_code": "EORI", "number": DE_EORI})
    assert eori.status_code == 201
    wrong = await post(client, other_ws, {"type_code": "VAT", "number": "DE987654321"})
    assert wrong.status_code == 422
    gstin = await post(client, other_ws, {"type_code": "GSTIN", "number": GSTIN})
    assert gstin.status_code == 422
    # A registration from another jurisdiction is checked by that country's pack.
    foreign = await post(client, other_ws, {"type_code": "IEC", "number": IEC, "country": "IN"})
    assert foreign.status_code == 201
    assert foreign.json()["country"] == "IN"
    other = await post(
        client, other_ws, {"type_code": "OTHER", "number": "Zoll 77", "valid_to": "2027-01-01"}
    )
    assert other.status_code == 201


async def test_update_archive_and_concurrency(client: httpx.AsyncClient, ws: Workspace) -> None:
    reg = (
        await post(
            client, ws, {"type_code": "RCMC", "number": "CHEMEXCIL/1", "valid_to": "2030-03-31"}
        )
    ).json()
    url = f"{REG}/{reg['id']}"
    assert (
        await client.patch(url, json={"issuer": "CHEMEXCIL"}, headers=ws.headers())
    ).status_code == 428
    r = await client.patch(url, json={"issuer": "CHEMEXCIL"}, headers=if_match(ws.headers(), 1))
    assert r.status_code == 200
    assert r.json()["version"] == 2
    stale = await client.patch(url, json={"issuer": "x"}, headers=if_match(ws.headers(), 1))
    assert stale.status_code == 412
    dates = await client.patch(
        url, json={"valid_from": "2031-01-01"}, headers=if_match(ws.headers(), 2)
    )
    assert dates.status_code == 422
    assert (await client.delete(url, headers=if_match(ws.headers(), 2))).status_code == 204
    assert (await client.get(url, headers=ws.headers())).status_code == 404
    archived = (
        await client.get(REG, params={"include_archived": "true"}, headers=ws.headers())
    ).json()
    assert archived["items"][0]["archived_at"] is not None
    audit = (
        await client.get(
            f"{API}/audit", params={"subject_type": "company_registration"}, headers=ws.headers()
        )
    ).json()
    assert len(audit["items"]) == 3


async def test_registration_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    reg = (await post(client, ws, {"type_code": "IEC", "number": IEC})).json()
    for role in (Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.FINANCE, Role.VIEWER):
        m = await add_member(client, ws, role)
        assert (await client.get(REG, headers=m.headers)).status_code == 200
        r = await client.post(REG, json={"type_code": "PAN", "number": IEC}, headers=m.headers)
        assert r.status_code == 403
    admin = await add_member(client, ws, Role.ADMIN)
    r = await client.post(REG, json={"type_code": "PAN", "number": IEC}, headers=admin.headers)
    assert r.status_code == 201
    assert (await client.get(f"{REG}/{reg['id']}", headers=other_ws.headers())).status_code == 404


async def test_expiry_reminders_raise_a_task_and_a_notification(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    ws = await make_workspace()
    await client.patch(f"{API}/workspace", json={"timezone": "Asia/Kolkata"}, headers=ws.headers())
    with clock.frozen_at(NOW):
        lut = await post(
            client, ws, {"type_code": "LUT", "number": "AD2703190001234", "valid_to": "2027-01-15"}
        )
        assert lut.status_code == 201, lut.text
        assert lut.json()["status"] == "active"
        assert lut.json()["days_to_expiry"] == 45
    reg_id = uuid.UUID(lut.json()["id"])
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        timers = list(
            (
                await s.execute(
                    select(Timer).where(Timer.subject_id == reg_id).order_by(Timer.due_at)
                )
            ).scalars()
        )
    # 60 days before is already past; 30, 7 and 0 days at 09:00 Asia/Kolkata.
    assert [t.payload["offset"] for t in timers] == [30, 7, 0]
    assert timers[0].due_at == datetime(2026, 12, 16, 3, 30, tzinfo=UTC)

    service = TimerDispatchService(ws.sessions)
    at = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)
    with clock.frozen_at(at):
        report = await service.fire_due(ctx, now=at)
        assert report.fired == 1
        again = await service.fire_due(ctx, now=at)
        assert again.fired == 0
    async with tenant_session(ctx, ws.sessions) as s:
        tasks = list((await s.execute(select(Task).where(Task.subject_id == reg_id))).scalars())
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == reg_id,
                        DomainEvent.type == "registration.expiring",
                    )
                )
            ).scalars()
        )
    assert len(tasks) == 1
    assert tasks[0].title.startswith("Renew Letter of Undertaking")
    assert tasks[0].source == "timer"
    assert tasks[0].due_at == datetime(2027, 1, 15, tzinfo=UTC)
    assert len(events) == 1
    assert events[0].payload["days_left"] == 30

    # A new expiry date reschedules; the old timers no longer fire.
    with clock.frozen_at(at):
        r = await client.patch(
            f"{REG}/{reg_id}", json={"valid_to": "2028-03-31"}, headers=if_match(ws.headers(), 1)
        )
        assert r.status_code == 200
    async with tenant_session(ctx, ws.sessions) as s:
        pending = list(
            (
                await s.execute(
                    select(Timer).where(Timer.subject_id == reg_id, Timer.status == "pending")
                )
            ).scalars()
        )
    assert {t.payload["valid_to"] for t in pending} == {"2028-03-31"}
    later = datetime(2027, 1, 16, 4, 0, tzinfo=UTC)
    with clock.frozen_at(later):
        assert (await service.fire_due(ctx, now=later)).fired == 0


async def test_reverting_the_expiry_date_re_arms_its_reminders(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)

    async def pending(reg_id: uuid.UUID) -> list[tuple[str, int]]:
        async with tenant_session(ctx, ws.sessions) as s:
            rows = (
                await s.execute(
                    select(Timer)
                    .where(Timer.subject_id == reg_id, Timer.status == "pending")
                    .order_by(Timer.due_at)
                )
            ).scalars()
            return [(t.payload["valid_to"], t.payload["offset"]) for t in rows]

    with clock.frozen_at(NOW):
        r = await post(
            client, ws, {"type_code": "LUT", "number": "AD2703190001234", "valid_to": "2027-06-30"}
        )
        assert r.status_code == 201, r.text
        reg_id = uuid.UUID(r.json()["id"])
        first = await pending(reg_id)
        assert first == [("2027-06-30", n) for n in (60, 30, 7, 0)]
        for version, valid_to in ((1, "2027-09-30"), (2, "2027-06-30")):
            changed = await client.patch(
                f"{REG}/{reg_id}",
                json={"valid_to": valid_to},
                headers=if_match(ws.headers(), version),
            )
            assert changed.status_code == 200, changed.text
        assert await pending(reg_id) == first


async def test_already_expired_registration_reminds_now(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    with clock.frozen_at(NOW):
        r = await post(
            client, ws, {"type_code": "AEO", "number": "INAEO/T1/2020/1", "valid_to": "2026-11-01"}
        )
        assert r.status_code == 201
        assert r.json()["status"] == "expired"
        ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
        report = await TimerDispatchService(ws.sessions).fire_due(ctx, now=NOW)
        assert report.fired >= 1
    async with tenant_session(ctx, ws.sessions) as s:
        task = (
            await s.execute(select(Task).where(Task.subject_id == uuid.UUID(r.json()["id"])))
        ).scalar_one()
    assert "expired on 01 Nov 2026" in task.title
    assert date(2026, 11, 1) < NOW.date() + timedelta(days=1)


async def test_one_primary_gstin_per_entity(client: httpx.AsyncClient, ws: Workspace) -> None:
    ids = []
    for code in ("WH-A", "WH-B"):
        loc = await client.post(
            f"{API}/locations",
            json={
                "code": code, "name": code, "kind": "warehouse", "line1": "Plot 9",
                "city": "Vapi", "country": "IN",
            },
            headers=ws.headers(),
        )  # fmt: skip
        assert loc.status_code == 201, loc.text
        ids.append(loc.json()["id"])
    first = await post(
        client,
        ws,
        {"type_code": "GSTIN", "number": GSTIN, "location_id": ids[0], "is_primary": True},
    )
    assert first.status_code == 201, first.text
    assert first.json()["is_primary"] is True
    second = await post(
        client, ws, {"type_code": "GSTIN", "number": "24KCNJD4522E4Z1", "location_id": ids[1]}
    )
    assert second.status_code == 201, second.text
    assert second.json()["is_primary"] is False
    r = await client.patch(
        f"{REG}/{second.json()['id']}",
        json={"is_primary": True},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_primary"] is True
    assert r.json()["version"] == 2
    again = await client.get(f"{REG}/{first.json()['id']}", headers=ws.headers())
    assert again.json()["is_primary"] is False
    assert again.json()["version"] == 2
    # the registration that lost the flag is audited too (#949)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        logged = (
            (
                await db.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(first.json()["id"]),
                        DomainEvent.type == "registration.updated",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(logged) == 1


async def _gstin(client: httpx.AsyncClient, ws: Workspace, number: str, **extra: object) -> dict:
    r = await post(client, ws, {"type_code": "GSTIN", "number": number, **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def test_primary_can_be_unset_and_archiving_frees_the_slot(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _gstin(client, ws, GSTIN, is_primary=True)
    unset = await client.patch(
        f"{REG}/{a['id']}", json={"is_primary": False}, headers=if_match(ws.headers(), a["version"])
    )
    assert unset.status_code == 200, unset.text
    assert unset.json()["is_primary"] is False
    marked = await client.patch(
        f"{REG}/{a['id']}", json={"is_primary": True}, headers=if_match(ws.headers(), 2)
    )
    assert marked.json()["is_primary"] is True
    gone = await client.delete(f"{REG}/{a['id']}", headers=if_match(ws.headers(), 3))
    assert gone.status_code == 204, gone.text
    b = await _gstin(client, ws, "24KCNJD4522E4Z1", is_primary=True)
    assert b["is_primary"] is True


async def test_primary_is_per_entity(client: httpx.AsyncClient, ws: Workspace) -> None:
    ent = await client.post(
        f"{API}/entities",
        json={
            "code": "GUJ",
            "legal_name": "Second Co",
            "country": "IN",
            "base_currency": "INR",
            "timezone": "Asia/Kolkata",
        },
        headers=ws.headers(),
    )
    assert ent.status_code == 201, ent.text
    mine = await _gstin(client, ws, GSTIN, is_primary=True)
    other = await _gstin(client, ws, "24KCNJD4522E4Z1", is_primary=True, entity_id=ent.json()["id"])
    assert other["is_primary"] is True
    again = await client.get(f"{REG}/{mine['id']}", headers=ws.headers())
    assert again.json()["is_primary"] is True
    assert again.json()["version"] == mine["version"]


async def test_primary_is_rejected_on_non_gstin_types(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await post(client, ws, {"type_code": "IEC", "number": IEC, "is_primary": True})
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "primary_only_for_gstin"
    made = await post(client, ws, {"type_code": "IEC", "number": IEC})
    assert made.status_code == 201, made.text
    patched = await client.patch(
        f"{REG}/{made.json()['id']}",
        json={"is_primary": True},
        headers=if_match(ws.headers(), 1),
    )
    assert patched.status_code == 422, patched.text
    assert patched.json()["details"]["code"] == "primary_only_for_gstin"
