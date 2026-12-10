"""#700: Purser's answer language (AC2-AC4, AC6), on a scripted fake Claude."""

from __future__ import annotations

import httpx
from sqlalchemy import text

from app.clients.llm.base import LLMRequest
from app.clients.llm.fake import FakeReply
from app.clients.stream.fake import MemoryStreamBus
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import Demo, ask, current_user, system_ctx
from tests.integration.purser.test_purser_roles import ROLE_OFF, counts, restrict
from tests.purser_support import PurserRouter, call, cite, records, say

BASE = "/api/v1/purser/conversations"
UNSUPPORTED = "answer_language_unsupported"
NATIVE_QTY = "\u096f\u096b\u0966"  # Devanagari 950
NATIVE_VALUE = "\u0967\u0968,\u096a\u0966\u0966.\u0966\u0966"  # Devanagari 12,400.00


async def set_locale(ws: Workspace, headers: dict[str, str], locale: str) -> None:
    user = await current_user(ws, headers)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE users SET locale = :l WHERE id = :id"), {"l": locale, "id": user.user_id}
        )


async def new_conversation(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await client.post(BASE, json={}, headers=headers)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def system_text(pr: PurserRouter) -> str:
    return pr.planner_calls()[-1].request.system


async def test_native_digits_stored_as_ascii(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, bus: MemoryStreamBus, pr: PurserRouter
) -> None:
    def answer(req: LLMRequest) -> FakeReply:
        shipment = next(r["id"] for r in records(req, "shipment") if r["label"] == "EXP-0377")
        return say(f"EXP-0377: {NATIVE_QTY} KGS, USD {NATIVE_VALUE} {cite('shipment', shipment)}")

    pr.script(call(("search_shipments", {"q": "EXP-0377"})), answer)
    before = len(bus.published)
    _, msg = await ask(client, ws, "EXP-0377 में कितना माल है?")
    assert msg["status"] == "complete"
    assert (
        msg["content"] == f"EXP-0377: 950 KGS, USD 12,400.00 {cite('shipment', str(demo.delayed))}"
    )
    assert [c["id"] for c in msg["citations"]] == [str(demo.delayed)]
    streamed = "".join(
        str(m.payload["text"]) for m in bus.published[before:] if m.type == "purser.delta"
    )
    assert "950 KGS" in streamed
    assert not any(not ch.isascii() and ch.isdecimal() for ch in streamed + msg["content"])


async def test_fallback_from_profile_language_in_prompt(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("ઠીક છે."))
    member = await ws.add_member(Role.OPERATIONS)
    await set_locale(ws, member, "gu-IN")
    await ask(client, ws, "EXP-0377?", member)
    prompt = system_text(pr)
    assert "Language:" in prompt
    assert "answer in Gujarati (gu)." in prompt
    assert "Always answer in" not in prompt


async def test_english_when_nothing_else_is_set(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("One."))
    await ask(client, ws, "EXP-0377?")
    assert "answer in English (en)." in system_text(pr)


async def test_chosen_language_in_prompt(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("ठीक है।"))
    cid = await new_conversation(client, ws.headers())
    r = await client.post(
        f"{BASE}/{cid}/messages",
        json={"content": "What is on hold?", "answer_language": "HI-in"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert "Always answer in Hindi (hi): the person chose this language." in system_text(pr)


async def test_unsupported_language_422_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Fine."))
    cid = await new_conversation(client, ws.headers())
    before = await counts(ws)
    runs = len(pr.planner_calls())
    for bad in ("xx", "klingon"):
        r = await client.post(
            f"{BASE}/{cid}/messages",
            json={"content": "Hi", "answer_language": bad},
            headers=ws.headers(),
        )
        assert r.status_code == 422, r.text
        details = r.json()["details"]
        assert details["code"] == UNSUPPORTED
        assert details["supported"] == sorted(details["supported"])
        assert {"hi", "gu", "ar", "en"} <= set(details["supported"])
    assert await counts(ws) == before
    assert len(pr.planner_calls()) == runs
    detail = await client.get(f"{BASE}/{cid}", headers=ws.headers())
    assert detail.json()["messages"] == []


async def test_other_tenant_404_with_language(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, pr: PurserRouter
) -> None:
    cid = await new_conversation(client, ws.headers())
    for language in ("hi", "xx"):
        r = await client.post(
            f"{BASE}/{cid}/messages",
            json={"content": "Hi", "answer_language": language},
            headers=other_ws.headers(),
        )
        assert r.status_code == 404, r.text
    assert pr.planner_calls() == []


async def test_role_refusal_before_language_check(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    ops = await ws.add_member(Role.OPERATIONS)
    cid = await new_conversation(client, ops)
    await restrict(client, ws, purser_roles=["sales"])
    for language in ("hi", "xx"):
        r = await client.post(
            f"{BASE}/{cid}/messages",
            json={"content": "Hi", "answer_language": language},
            headers=ops,
        )
        assert r.status_code == 403, r.text
        assert r.json()["details"]["code"] == ROLE_OFF
    assert pr.planner_calls() == []
