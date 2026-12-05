"""API messages in the person's language, end to end (ADR 0419): the member's profile language,
else Accept-Language, else English; notifications in the recipient's language; the languages
reference list; English unchanged."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock, copy
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.record_timers import handle_digest
from app.services.timer_handlers import TimerJob, registry
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party, rows

pytestmark = pytest.mark.asyncio

ME = f"{API}/me"
NOTIFICATIONS = f"{API}/notifications"
LANGUAGES = f"{API}/reference/languages"
PREFS = f"{API}/me/notification-preferences"


def _missing_requirement() -> str:
    return f"{API}/orders/requirements/{uuid.uuid4()}"


async def _set_language(client: httpx.AsyncClient, headers: dict[str, str], lang: str) -> None:
    await ok(await client.patch(ME, json={"language": lang}, headers=headers))


async def _mine(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = (await ok(await client.get(NOTIFICATIONS, headers=headers)))[
        "items"
    ]
    return items


# ---------------------------------------------------------------- AC1


async def test_ac1_member_language_es_answers_a_404_in_spanish(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    english = await client.get(_missing_requirement(), headers=ws.headers())
    await _set_language(client, ws.headers(), "es")
    # The profile language wins over the browser's header.
    r = await client.get(_missing_requirement(), headers={**ws.headers(), "Accept-Language": "fr"})
    assert r.status_code == 404
    assert r.headers["content-language"] == "es"
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["detail"] == "No encontramos esa consulta."
    assert body["lang"] == "es"
    assert body["title"] == "No encontrado"
    # Same machine-readable parts as the English answer.
    assert body["type"] == english.json()["type"]
    assert body["status"] == english.json()["status"] == 404
    assert body.get("details") == english.json().get("details")


# ---------------------------------------------------------------- AC2


async def test_ac2_without_a_profile_language_accept_language_decides(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(
        _missing_requirement(), headers={**ws.headers(), "Accept-Language": "fr-CA"}
    )
    assert r.status_code == 404
    assert r.headers["content-language"] == "fr"
    assert r.json()["detail"] == "Nous n'avons pas trouvé cette demande."
    assert r.json()["lang"] == "fr"
    r = await client.get(
        _missing_requirement(), headers={**ws.headers(), "Accept-Language": "de-DE,de;q=0.9"}
    )
    assert r.headers["content-language"] == "en"
    assert r.json()["detail"] == "Requirement not found."
    assert "lang" not in r.json()


async def test_ac2_a_profile_language_without_a_catalog_uses_accept_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _set_language(client, ws.headers(), "de-CH")
    r = await client.get(_missing_requirement(), headers={**ws.headers(), "Accept-Language": "ar"})
    assert r.headers["content-language"] == "ar"
    assert r.json()["detail"] == "لم نعثر على هذا الاستفسار."


# ---------------------------------------------------------------- AC4


async def test_ac4_notifications_are_written_in_each_recipients_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Assigned in a French request: the Spanish-speaking assignee reads Spanish (title, email
    footer); a member without a language reads English, never the actor's French."""
    es_member = await ws.add_member(Role.OPS, name="Lucia Synthetic")
    en_member = await ws.add_member(Role.OPS, name="Ravi Synthetic")
    await _set_language(client, es_member, "es")
    p = await party(client, ws, "Valparaiso Synthetic SA")
    owner_fr = {**ws.headers(), "Accept-Language": "fr"}
    for member in (es_member, en_member):
        await ok(
            await client.post(
                f"{API}/tasks",
                json={
                    "subject_type": "party",
                    "subject_id": p["id"],
                    "title": "Confirm terms",
                    "assignee_user_id": str(await member_id(ws, member)),
                },
                headers=owner_fr,
            ),
            201,
        )
    [es_note] = await _mine(client, es_member)
    assert es_note["title"] == "Synthetic Owner le asignó una tarea"
    assert es_note["body"] == "Confirm terms · Valparaiso Synthetic SA"
    [en_note] = await _mine(client, en_member)
    assert en_note["title"] == "Synthetic Owner assigned you a task"


async def test_ac4_a_worker_event_notifies_in_the_recipients_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A task reminder raised by a background job (no request, system actor)."""
    member = await ws.add_member(Role.OPS)
    await _set_language(client, member, "fr")
    recipient = await member_id(ws, member)
    p = await party(client, ws, "Lyon Synthetic SARL")
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await EventRepository(s).append(
            ctx,
            type="task.reminder_due",
            subject_type="task",
            subject_id=uuid.uuid4(),
            payload={
                "recipient_id": str(recipient),
                "record_id": p["id"],
                "record_type": "party",
                "title": "Send the samples",
            },
        )
    [note] = await _mine(client, member)
    assert note["kind"] == "task_reminder"
    assert note["title"] == "Rappel : Send the samples"


async def test_ac4_the_daily_digest_is_written_in_the_members_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The digest timer runs outside any request: subject, intro and footer come in the member's
    profile language (the listed titles are the notifications' own, already per recipient)."""
    member = await ws.add_member(Role.OPS)
    await _set_language(client, member, "es")
    recipient = await member_id(ws, member)
    await ok(await client.put(PREFS, json={"daily_digest": True, "digest_hour": 7}, headers=member))
    p = await party(client, ws)
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "body": "digest me",
                "mentioned_user_ids": [str(recipient)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert registry.get("notification.digest") is handle_digest
    job = TimerJob(
        id=uuid.uuid4(),
        kind="notification.digest",
        subject_type="user",
        subject_id=recipient,
        due_at=clock.now() + timedelta(minutes=1),
        payload={"digest_hour": 7},
    )
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await handle_digest(ctx_for(ws), UnitOfWork(s), job)
    [(subject, body)] = await rows(
        ws,
        "SELECT payload->>'subject', payload->>'body_text' FROM outbox"
        " WHERE subject_id = :id AND idempotency_key LIKE 'digest:%'",
        id=recipient,
    )
    assert subject == "EximFlow: 1 novedades para usted"
    assert body.startswith("Esto es lo que ha pasado desde su último resumen:")
    assert body.endswith("Elija qué correos recibe en Configuración > Perfil > Notificaciones.")


async def test_stored_audit_summaries_stay_english_in_a_spanish_request(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The audit log is shared: a summary written during a Spanish request is English."""
    member = await ws.add_member(Role.OPS)
    await _set_language(client, member, "es")
    r = await client.put(PREFS, json={"daily_digest": True, "digest_hour": 9}, headers=member)
    await ok(r)
    assert r.headers["content-language"] == "es"
    summaries = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_type = 'notification_preferences'"
        " AND actor_id = :id",
        id=await member_id(ws, member),
    )
    assert [row[0] for row in summaries] == ["Notification preferences updated"]


# ---------------------------------------------------------------- AC5


async def test_ac5_reference_languages_lists_en_ar_es_fr(client: httpx.AsyncClient) -> None:
    r = await client.get(LANGUAGES)
    assert r.status_code == 200
    assert r.headers["content-language"] == "en"
    assert "accept-language" in r.headers["vary"].lower()
    rows = r.json()
    assert [row["code"] for row in rows][:4] == ["en", "ar", "es", "fr"]
    by_code = {row["code"]: row for row in rows}
    assert all(by_code[c]["api"] is True for c in ("en", "ar", "es", "fr"))
    assert by_code["en"] == {"code": "en", "name": "English", "api": True, "documents": True}
    assert by_code["ar"]["documents"] is True  # compose prints Arabic invoices and packing lists
    assert by_code["es"]["documents"] is False
    r = await client.get(LANGUAGES, headers={"Accept-Language": "es"})
    assert {row["code"]: row["name"] for row in r.json()}["fr"] == "Francés"


# ---------------------------------------------------------------- AC6


def _without_trace(r: httpx.Response) -> bytes:
    """The body bytes with the per-request `traceId` member cut out (exact bytes otherwise)."""
    trace = r.headers.get("x-request-id")
    if trace is None or not r.headers["content-type"].startswith("application/problem+json"):
        return r.content
    return r.content.replace(f',"traceId":"{trace}"'.encode(), b"")


async def test_ac6_english_responses_are_byte_identical(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A sample of English answers (a 404 problem, a validation problem, a list) is the same with
    no header, `en` and an unsupported language, and carries no `lang`. Problem bodies are
    compared without `traceId`, which is new on every request."""
    path = _missing_requirement()
    samples: list[set[bytes]] = [set(), set(), set()]
    for extra in ({}, {"Accept-Language": "en"}, {"Accept-Language": "de"}):
        headers = {**ws.headers(), **extra}
        not_found = await client.get(path, headers=headers)
        invalid = await client.patch(ME, json={"language": "not a tag"}, headers=headers)
        listing = await client.get(NOTIFICATIONS, headers=headers)
        for bucket, r in zip(samples, (not_found, invalid, listing), strict=True):
            bucket.add(_without_trace(r))
    assert [len(bucket) for bucket in samples] == [1, 1, 1]
    problem = (await client.get(path, headers=ws.headers())).json()
    assert problem["detail"] == dict.__getitem__(copy.ORDERS, "requirement_not_found")
    assert problem["title"] == "Not found"
    assert "lang" not in problem


# Captured on origin/dev 3cc5994f (before #338) with the same requests, `traceId` cut out. The
# English answers after #338 must be exactly these bytes, whatever English header is sent.
FIXED_REQUIREMENT = f"{API}/orders/requirements/00000000-0000-4000-8000-000000000338"
GOLDEN_BEFORE_338: dict[str, tuple[int, bytes]] = {
    "not_found": (
        404,
        b'{"type":"https://eximflow.online/problems/not-found","title":"Not found","status":404,'
        b'"instance":"/api/v1/orders/requirements/00000000-0000-4000-8000-000000000338",'
        b'"detail":"Requirement not found."}',
    ),
    "invalid": (
        422,
        b'{"type":"https://eximflow.online/problems/validation","title":"Some fields need '
        b'attention","status":422,"instance":"/api/v1/me","errors":[{"loc":["body","language"],'
        b'"msg":"String should match pattern \'^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$\'",'
        b'"type":"string_pattern_mismatch"}]}',
    ),
    "unauthenticated": (
        401,
        b'{"type":"https://eximflow.online/problems/unauthenticated","title":"Sign in required",'
        b'"status":401,"instance":"/api/v1/me","detail":"Sign in to continue."}',
    ),
    "no_route": (
        404,
        b'{"type":"https://eximflow.online/problems/not-found","title":"Not found","status":404,'
        b'"instance":"/api/v1/no-such-route-338","detail":"Not Found"}',
    ),
}


async def test_ac6_english_problems_match_the_bytes_captured_before_338(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for extra in ({}, {"Accept-Language": "en"}, {"Accept-Language": "de-DE,en;q=0.5"}):
        answers = {
            "not_found": await client.get(FIXED_REQUIREMENT, headers={**ws.headers(), **extra}),
            "invalid": await client.patch(
                ME, json={"language": "not a tag"}, headers={**ws.headers(), **extra}
            ),
            "unauthenticated": await client.get(ME, headers=extra),
            "no_route": await client.get(f"{API}/no-such-route-338", headers=extra),
        }
        for name, r in answers.items():
            status, golden = GOLDEN_BEFORE_338[name]
            assert (r.status_code, _without_trace(r)) == (status, golden), (name, extra)
            assert r.headers["content-type"] == "application/problem+json"
            assert r.headers["content-language"] == "en"
