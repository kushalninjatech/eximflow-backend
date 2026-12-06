"""Shared helpers for the timer-language tests (#571, ADR 0419): a finance member who reads
Spanish and one with no language, and what each was sent (in-app title, email subject, footer)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
import pytest

from app.core import copy
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, member_id, ok, rows

ES_FOOTER = "Elija qué correos recibe en Configuración > Perfil > Notificaciones."
EN_FOOTER = "Change which emails you get in Settings > Profile > Notifications."


@dataclass(frozen=True)
class Sent:
    title: str
    subject: str
    body_text: str


ES_MARK = "[ES]"


def spanish_expiry_title(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give `es` an `expiry_reminder` title (the shipped catalog has none), so the in-app title
    must be rendered inside the recipient's `copy_language` to differ from English."""
    group = copy.NOTIFICATION_TEXT
    english = dict.__getitem__(group, "expiry_reminder")
    translated = {**english, "title": f"{ES_MARK} {english['title']}"}
    group._overlay("es")
    monkeypatch.setitem(group._overlays["es"], "expiry_reminder", translated)


async def spanish_and_english(
    client: httpx.AsyncClient, ws: Workspace, role: Role = Role.FINANCE
) -> tuple[uuid.UUID, uuid.UUID]:
    """Two members of `role`: the first with profile language `es`, the second with none."""
    es = await ws.add_member(role, name="Lucia Synthetic")
    en = await ws.add_member(role, name="Ravi Synthetic")
    await ok(await client.patch(f"{API}/me", json={"language": "es"}, headers=es))
    # Expiry reminders are not emailed by default: both members ask for the email.
    for headers in (es, en):
        await ok(
            await client.put(
                f"{API}/me/notification-preferences",
                json={"channels": {"expiry_reminder": {"in_app": True, "email": True}}},
                headers=headers,
            )
        )
    return await member_id(ws, es), await member_id(ws, en)


async def sent_to(ws: Workspace, subject_id: str) -> dict[uuid.UUID, Sent]:
    """Per recipient: the notification title and the email queued for it, for one record."""
    found = await rows(
        ws,
        "SELECT n.recipient_id, n.title, o.payload->>'subject', o.payload->>'body_text'"
        " FROM notifications n JOIN outbox o ON o.idempotency_key = 'notification:' || n.id"
        " WHERE n.subject_id = :sid",
        sid=uuid.UUID(subject_id),
    )
    # One row per recipient (a redelivery must not add a second notification or email).
    assert len({r[0] for r in found}) == len(found), "a recipient got more than one notification"
    return {r[0]: Sent(r[1], r[2], r[3]) for r in found}
