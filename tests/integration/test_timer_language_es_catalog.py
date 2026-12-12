"""A scrip expiry reminder reads in Spanish for a Spanish member, with the shipped es catalog
(#580, ADR 0419): no monkeypatched title, the real catalog text."""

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
    sent_to,
    spanish_and_english,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_ac5_scrip_reminder_is_spanish_for_a_spanish_recipient(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    es, en = await spanish_and_english(client, ws)
    made = await record(client, ws)
    at60 = datetime(2028, 9, 21, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at60) == 1
    assert await _fire(ws, at60) == 0  # redelivery: one notification per member
    sent = await sent_to(ws, made["id"])
    assert {es, en} <= set(sent)
    assert "expira en 60 días" in sent[es].title
    assert sent[es].subject == sent[es].title
    assert "Quedan" in sent[es].body_text
    assert sent[es].body_text.endswith(ES_FOOTER)
    assert "expires in 60 days" in sent[en].title
    assert "is left on this scrip" in sent[en].body_text
    assert sent[en].body_text.endswith(EN_FOOTER)
