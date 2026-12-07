"""Scrip expiry reminders in Arabic for an Arabic-reading recipient (#583, ADR 0419)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.test_scrips_api import NOW, _fire, record
from tests.integration.records.conftest import API, member_id, ok
from tests.integration.timer_language_support import Sent, sent_to


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _arabic_and_english(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[uuid.UUID, uuid.UUID]:
    """Two finance members: the first with profile language `ar`, the second with none."""
    ar = await ws.add_member(Role.FINANCE, name="Omar Synthetic")
    en = await ws.add_member(Role.FINANCE, name="Ravi Synthetic")
    await ok(await client.patch(f"{API}/me", json={"language": "ar"}, headers=ar))
    for headers in (ar, en):
        await ok(
            await client.put(
                f"{API}/me/notification-preferences",
                json={"channels": {"expiry_reminder": {"in_app": True, "email": True}}},
                headers=headers,
            )
        )
    return await member_id(ws, ar), await member_id(ws, en)


async def test_ac5_scrip_reminder_is_in_the_recipients_language(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ar, en = await _arabic_and_english(client, ws)
    made = await record(client, ws)
    at60 = datetime(2028, 9, 21, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at60) == 1
    assert await _fire(ws, at60) == 0  # redelivery: one notification per member
    sent: dict[uuid.UUID, Sent] = await sent_to(ws, made["id"])
    assert set(sent) >= {ar, en}
    assert "خلال 60 يومًا" in sent[ar].title
    assert "expires in 60 days" not in sent[ar].title
    assert "60 days" not in sent[ar].body_text
    assert "يومًا" in sent[ar].body_text
    assert "expires in 60 days" in sent[en].title
