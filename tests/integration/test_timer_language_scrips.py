"""Scrip expiry reminders in each recipient's language (#571, ADR 0419)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.payments.test_scrips_api import NOW, _fire, record
from tests.integration.timer_language_support import (
    EN_FOOTER,
    ES_FOOTER,
    ES_MARK,
    sent_to,
    spanish_and_english,
    spanish_expiry_title,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_ac1_ac2_expiry_reminder_in_each_members_language(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    spanish_expiry_title(monkeypatch)
    es, en = await spanish_and_english(client, ws)
    made = await record(client, ws)
    at60 = datetime(2028, 9, 21, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at60) == 1
    assert await _fire(ws, at60) == 0  # redelivery: one notification per member
    sent = await sent_to(ws, made["id"])
    assert sent[es].body_text.endswith(ES_FOOTER)
    assert sent[en].body_text.endswith(EN_FOOTER)
    assert sent[es].subject == sent[es].title
    assert sent[es].title.startswith(ES_MARK)
    assert not sent[en].title.startswith(ES_MARK)
    assert "expires in 60 days" in sent[en].title
    assert {es, en} <= set(sent)
