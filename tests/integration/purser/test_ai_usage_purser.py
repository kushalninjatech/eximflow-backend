"""The `assistant_questions` meter on Purser (ADR 0214): a completed answer counts one question;
an answer that stopped (providers down) is free; a used-up `pause` allowance answers 409
`allowance_exhausted` and earlier conversations stay readable."""

from __future__ import annotations

import httpx

from app.clients.llm.base import ProviderUnavailableError
from app.core.ai_usage import AllowanceBehaviour, Meter
from tests.integration.ai_usage.support import events, set_allowance, used
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import ask
from tests.purser_support import TASK, PurserRouter, say

QUESTIONS = Meter.ASSISTANT_QUESTIONS
CONVERSATIONS = "/api/v1/purser/conversations"


async def test_a_completed_answer_counts_one_question(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Nothing is on hold today."))
    cid, answer = await ask(client, ws, "Which shipments are on hold?")
    assert answer["status"] == "complete"
    [event] = await events(ws, QUESTIONS)
    assert str(event.subject_id) == cid
    assert event.subject_type == "purser_conversation"
    assert event.feature == "purser"
    assert event.idempotency_key == f"assistant_questions:purser_answer:{answer['id']}"
    assert event.actor_type == "human"


async def test_an_answer_that_stopped_is_free(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.fake.push(TASK, ProviderUnavailableError("anthropic", "a-1", "down"))
    _cid, answer = await ask(client, ws, "Which shipments are on hold?")
    assert answer["status"] != "complete"
    assert await events(ws, QUESTIONS) == []


async def test_a_used_up_pause_allowance_pauses_purser(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    await set_allowance(ws, QUESTIONS, 1, AllowanceBehaviour.PAUSE)
    pr.script(say("Nothing is on hold today."))
    cid, _answer = await ask(client, ws, "Which shipments are on hold?")
    assert await used(ws, QUESTIONS) == 1
    calls = len(pr.planner_calls())

    r = await client.post(
        f"{CONVERSATIONS}/{cid}/messages", json={"content": "And tomorrow?"}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"] == {
        "code": "ai_feature_disabled",
        "feature": "purser",
        "reason": "allowance_exhausted",
    }
    assert (await client.post(CONVERSATIONS, json={}, headers=ws.headers())).status_code == 409
    assert len(pr.planner_calls()) == calls
    # What Purser answered before stays readable.
    r = await client.get(f"{CONVERSATIONS}/{cid}/messages", headers=ws.headers())
    assert r.status_code == 200
    assert await used(ws, QUESTIONS) == 1
