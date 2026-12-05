"""Web push (#98, ADR 0432) on the real database: registering devices, queueing a push per active
device through the outbox, sending through the fake push client, turning devices off, the
minimal payload, ownership and tenant isolation, and the channel being off without keys."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.clients.channels.base import SendError
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.push.base import PushError
from app.clients.push.fake import FakeWebPushClient
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.config import get_settings
from app.core.constants import Role
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_PUSH_KIND,
    PUSH_DISABLE_AFTER_FAILURES,
)
from app.db.session import tenant_session
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher
from app.services.push_sender import PushDeliverySender
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party, rows

pytestmark = pytest.mark.asyncio

CONFIG = f"{API}/me/push-config"
SUBS = f"{API}/me/push-subscriptions"
PREFS = f"{API}/me/notification-preferences"
KEYS = {"p256dh": "BSyntheticClientKey", "auth": "synthetic-auth"}
PUBLIC_KEY = "BSyntheticVapidPublicKey"


@pytest.fixture
def push_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The deployment has VAPID keys for one test."""
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", PUBLIC_KEY)
    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", "synthetic-private-key")
    monkeypatch.setenv("WEB_PUSH_SUBJECT", "mailto:ops@example.test")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def _endpoint() -> str:
    return f"https://push.example.test/send/{uuid.uuid4().hex}"


async def _subscribe(
    client: httpx.AsyncClient, headers: dict[str, str], endpoint: str | None = None
) -> tuple[str, dict[str, Any], int]:
    endpoint = endpoint or _endpoint()
    r = await client.post(
        SUBS,
        json={"endpoint": endpoint, "keys": KEYS, "user_agent": "Synthetic Browser 1.0"},
        headers=headers,
    )
    assert r.status_code in (200, 201), r.text
    return endpoint, r.json(), r.status_code


async def _mention(
    client: httpx.AsyncClient, ws: Workspace, who: uuid.UUID, *, name: str = "Busan Synthetic Co"
) -> dict[str, Any]:
    """The owner mentions `who` in a comment on a party; returns that member's notification."""
    p = await party(client, ws, name)
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "body": "please look at 1,250,000 USD",
                "mentioned_user_ids": [str(who)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    found = await rows(
        ws,
        "SELECT id, title FROM notifications WHERE recipient_id = :u AND kind = 'mention'"
        " ORDER BY created_at DESC",
        u=who,
    )
    return {"id": found[0][0], "title": found[0][1]}


async def _push_items(ws: Workspace) -> list[Any]:
    return list(
        await rows(
            ws,
            "SELECT payload, status, idempotency_key, subject_id, last_error FROM outbox"
            " WHERE kind = :k ORDER BY created_at, id",
            k=NOTIFICATION_PUSH_KIND,
        )
    )


def _dispatcher(ws: Workspace, push: FakeWebPushClient) -> OutboxDispatcher:
    return OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={
            NOTIFICATION_PUSH_KIND: PushDeliverySender(ws.sessions, push),
            NOTIFICATION_EMAIL_KIND: NotificationEmailSender(FakeSystemMailer()),
        },
    )


async def _dispatch(ws: Workspace, push: FakeWebPushClient) -> DispatchReport:
    return await _dispatcher(ws, push).dispatch_tenant(ws.tenant_id)


async def _sub_row(ws: Workspace, endpoint: str) -> Any:
    [row] = await rows(
        ws,
        "SELECT id, user_id, disabled_at, failure_count, last_success_at FROM push_subscriptions"
        " WHERE endpoint = :e",
        e=endpoint,
    )
    return row


# ------------------------------------------------------------------------------ AC1 and AC5


async def test_a_subscription_is_stored_with_encrypted_keys_and_the_same_endpoint_keeps_its_id(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    endpoint, first, status = await _subscribe(client, ws.headers())
    assert status == 201
    assert set(first) == {"id"}
    # Straight after the first insert (before any ORM update could seal the row).
    [raw] = await rows(
        ws, "SELECT p256dh, auth FROM push_subscriptions WHERE endpoint = :e", e=endpoint
    )
    assert raw[0].startswith("enc:v1:")
    assert raw[1].startswith("enc:v1:")
    assert "BSyntheticClientKey" not in raw[0]
    assert "synthetic-auth" not in raw[1]
    again, second, status = await _subscribe(client, ws.headers(), endpoint)
    assert (again, status, second) == (endpoint, 200, first)
    [stored] = await rows(
        ws,
        "SELECT p256dh, auth, user_agent, failure_count FROM push_subscriptions"
        " WHERE endpoint = :e",
        e=endpoint,
    )
    assert stored[0].startswith("enc:v1:")
    assert stored[1].startswith("enc:v1:")
    assert "BSyntheticClientKey" not in stored[0]
    assert stored[2:] == ("Synthetic Browser 1.0", 0)
    audit = await rows(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'push_subscription' AND subject_id = :i",
        i=uuid.UUID(first["id"]),
    )
    assert audit == [("create",)]


async def test_bad_subscriptions_are_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    for body in (
        {"endpoint": "http://push.example.test/x", "keys": KEYS},
        {"endpoint": _endpoint(), "keys": {"p256dh": "k"}},
        {"endpoint": _endpoint()},
        {"endpoint": _endpoint(), "keys": KEYS, "surprise": 1},
    ):
        r = await client.post(SUBS, json=body, headers=ws.headers())
        assert r.status_code == 422, body
    r = await client.post(SUBS, json={"endpoint": _endpoint(), "keys": KEYS})
    assert r.status_code == 401


async def test_deleting_turns_my_device_off_and_an_unknown_one_is_a_no_op(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    endpoint, _, _ = await _subscribe(client, ws.headers())
    r = await client.request("DELETE", SUBS, json={"endpoint": endpoint}, headers=ws.headers())
    assert r.status_code == 204
    assert (await _sub_row(ws, endpoint))[2] is not None
    # Again, and a stranger's endpoint: still 204.
    for ep in (endpoint, _endpoint()):
        r = await client.request("DELETE", SUBS, json={"endpoint": ep}, headers=ws.headers())
        assert r.status_code == 204
    # Registering it again turns it back on, same id.
    _, back, status = await _subscribe(client, ws.headers(), endpoint)
    assert status == 200
    assert str((await _sub_row(ws, endpoint))[0]) == back["id"]
    assert (await _sub_row(ws, endpoint))[2] is None


async def test_a_member_cannot_remove_another_members_device(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    endpoint, _, _ = await _subscribe(client, ws.headers())
    r = await client.request("DELETE", SUBS, json={"endpoint": endpoint}, headers=ops)
    assert r.status_code == 204  # nothing tells ops it exists
    assert (await _sub_row(ws, endpoint))[2] is None  # still on for the owner


async def test_a_browser_another_member_signs_in_on_moves_to_them(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    endpoint, first, _ = await _subscribe(client, ws.headers())
    _, second, status = await _subscribe(client, ops, endpoint)
    assert (status, second) == (200, first)
    row = await _sub_row(ws, endpoint)
    assert row[1] == ops_id
    audit = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_type = 'push_subscription'"
        " AND action = 'update'",
    )
    assert len(audit) == 1


async def test_a_live_device_of_another_member_with_other_keys_is_not_taken_over(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    endpoint, first, _ = await _subscribe(client, ws.headers())
    r = await client.post(
        SUBS,
        json={"endpoint": endpoint, "keys": {"p256dh": "BOtherKey", "auth": "other-auth"}},
        headers=ops,
    )
    assert r.status_code == 409, r.text
    owner = await member_id(ws, ws.headers())
    assert (await _sub_row(ws, endpoint))[1] == owner
    # Once the owner turned it off, the browser may be claimed with any keys.
    await client.request("DELETE", SUBS, json={"endpoint": endpoint}, headers=ws.headers())
    r = await client.post(
        SUBS,
        json={"endpoint": endpoint, "keys": {"p256dh": "BOtherKey", "auth": "other-auth"}},
        headers=ops,
    )
    assert (r.status_code, r.json()) == (200, first), r.text


async def test_add_once_seals_the_keys_and_a_lost_race_returns_none(ws: Workspace) -> None:
    from app.models.push_subscription import PushSubscription
    from app.repositories.push_subscription import PushSubscriptionRepository

    endpoint = _endpoint()
    user = await member_id(ws, ws.headers())

    def new() -> PushSubscription:
        return PushSubscription(
            tenant_id=ws.tenant_id, user_id=user, endpoint=endpoint, p256dh="BPlainKey", auth="a"
        )

    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        repo = PushSubscriptionRepository(s)
        added = await repo.add_once(new())
        assert added is not None
        assert added.p256dh == "BPlainKey"
        assert await repo.add_once(new()) is None
    [raw] = await rows(
        ws, "SELECT p256dh, auth FROM push_subscriptions WHERE endpoint = :e", e=endpoint
    )
    assert raw[0].startswith("enc:v1:")
    assert raw[1].startswith("enc:v1:")


async def test_the_same_endpoint_may_exist_in_two_workspaces_and_each_sees_only_its_own(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    other = await make_workspace()
    endpoint = _endpoint()
    _, mine, status_a = await _subscribe(client, ws.headers(), endpoint)
    _, theirs, status_b = await _subscribe(client, other.headers(), endpoint)
    assert (status_a, status_b) == (201, 201)
    assert mine["id"] != theirs["id"]
    # Removing it in one workspace leaves the other's untouched.
    r = await client.request("DELETE", SUBS, json={"endpoint": endpoint}, headers=other.headers())
    assert r.status_code == 204
    assert (await _sub_row(ws, endpoint))[2] is None
    assert (await _sub_row(other, endpoint))[2] is not None


# ------------------------------------------------------------------------------ AC6


async def test_without_keys_the_config_says_off_and_nothing_is_queued(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    assert await ok(await client.get(CONFIG, headers=ws.headers())) == {
        "enabled": False,
        "public_key": None,
    }
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await _subscribe(client, ops)
    await _mention(client, ws, ops_id)
    assert await _push_items(ws) == []
    prefs = await ok(await client.get(PREFS, headers=ops))
    assert prefs["push_available"] is False


async def test_with_keys_the_config_gives_the_public_key_only(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    body = await ok(await client.get(CONFIG, headers=ws.headers()))
    assert body == {"enabled": True, "public_key": PUBLIC_KEY}
    assert (await client.get(CONFIG)).status_code == 401
    prefs = await ok(await client.get(PREFS, headers=ws.headers()))
    assert prefs["push_available"] is True


# ------------------------------------------------------------------------------ AC2 and AC4


async def test_a_mention_queues_one_push_per_device_and_sends_only_title_body_and_url(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    phone, _, _ = await _subscribe(client, ops)
    laptop, _, _ = await _subscribe(client, ops)
    await _subscribe(client, ws.headers())  # the owner's own device: the owner wrote the comment
    note = await _mention(client, ws, ops_id)

    items = await _push_items(ws)
    assert len(items) == 2
    assert {i[2] for i in items} == {
        f"notification-push:{note['id']}:{(await _sub_row(ws, ep))[0]}" for ep in (phone, laptop)
    }
    assert all(i[3] == note["id"] and i[1] == "pending" for i in items)
    for item in items:
        assert set(item[0]) == {
            "title",
            "body",
            "url",
            "subscription_id",
            "notification_id",
            "summary",
        }

    push = FakeWebPushClient()
    report = await _dispatch(ws, push)
    assert report.sent >= 2
    assert sorted(t.endpoint for t, _ in push.sent) == sorted([phone, laptop])
    for target, message in push.sent:
        assert message.model_dump() == {
            "title": "EximFlow",
            "body": "You were mentioned",
            "url": "/notifications",
        }
        assert target.p256dh == KEYS["p256dh"]  # decrypted from storage for sending
        dumped = message.model_dump_json()
        for secret in ("Busan", "1,250,000", "USD", "Synthetic Owner"):
            assert secret not in dumped
    # Sent once: a second run sends nothing.
    await _dispatch(ws, push)
    assert len(push.sent) == 2
    row = await _sub_row(ws, phone)
    assert row[4] is not None
    assert row[3] == 0


async def test_kinds_off_by_default_queue_nothing_until_the_member_turns_push_on(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await _subscribe(client, ops)
    prefs = await ok(await client.get(PREFS, headers=ops))
    kinds = {k["kind"]: k for k in prefs["kinds"]}
    assert {k for k, v in kinds.items() if v["push"]} == {
        "approval_waiting",
        "cutoff_near",
        "payment_overdue",
        "mention",
    }

    async def assign(title: str) -> None:
        p = await party(client, ws)
        await ok(
            await client.post(
                f"{API}/tasks",
                json={
                    "subject_type": "party",
                    "subject_id": p["id"],
                    "title": title,
                    "assignee_user_id": str(ops_id),
                },
                headers=ws.headers(),
            ),
            201,
        )

    await assign("Confirm terms")
    assert await _push_items(ws) == []  # task_assigned: in app and email, no push by default

    r = await client.put(
        PREFS,
        json={
            "channels": {
                "task_assigned": {"in_app": True, "email": False, "push": True},
                "mention": {"in_app": True, "email": False, "push": False},
            }
        },
        headers=ops,
    )
    saved = {k["kind"]: k for k in (await ok(r))["kinds"]}
    assert saved["task_assigned"]["push"] is True
    assert saved["mention"]["push"] is False
    await assign("Confirm terms again")
    assert len(await _push_items(ws)) == 1
    await _mention(client, ws, ops_id)
    assert len(await _push_items(ws)) == 1  # mention push was turned off


async def test_a_preference_saved_without_push_keeps_the_default(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await _subscribe(client, ops)
    await ok(
        await client.put(
            PREFS, json={"channels": {"mention": {"in_app": True, "email": False}}}, headers=ops
        )
    )
    await _mention(client, ws, ops_id)
    assert len(await _push_items(ws)) == 1


async def test_a_turned_off_device_gets_nothing_queued(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    endpoint, _, _ = await _subscribe(client, ops)
    await client.request("DELETE", SUBS, json={"endpoint": endpoint}, headers=ops)
    await _mention(client, ws, ops_id)
    assert await _push_items(ws) == []


# ------------------------------------------------------------------------------ AC3


async def test_a_gone_answer_turns_the_device_off_at_once(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    endpoint, _, _ = await _subscribe(client, ops)
    await _mention(client, ws, ops_id)
    push = FakeWebPushClient(
        fail_next=[PushError("gone", retryable=False, gone=True, status_code=410)]
    )
    await _dispatch(ws, push)
    assert push.sent == []
    row = await _sub_row(ws, endpoint)
    assert row[2] is not None
    assert [i[1] for i in await _push_items(ws)] == ["failed"]
    audit = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_type = 'push_subscription'"
        " AND action = 'update'",
    )
    assert len(audit) == 1
    events = await rows(
        ws, "SELECT type FROM domain_events WHERE type = 'push_subscription.disabled'"
    )
    assert events == [("push_subscription.disabled",)]
    # Later notifications are not queued for it.
    await _mention(client, ws, ops_id)
    assert len(await _push_items(ws)) == 1


async def test_five_failures_in_a_row_turn_it_off_and_a_success_resets_the_count(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    endpoint, _, _ = await _subscribe(client, ops)
    await _mention(client, ws, ops_id)
    [item] = await _push_items(ws)
    payload, key = item[0], item[2]
    push = FakeWebPushClient()
    sender = PushDeliverySender(ws.sessions, push)
    ctx = ctx_for(ws)

    async def attempt(error: PushError | None) -> None:
        if error is not None:
            push.fail_next.append(error)
        await sender.send(ctx, NOTIFICATION_PUSH_KIND, payload, idempotency_key=key)

    busy = PushError("push service answered 503", retryable=True, status_code=503)
    for _ in range(PUSH_DISABLE_AFTER_FAILURES - 1):
        with pytest.raises(SendError) as caught:
            await attempt(busy)
        assert caught.value.retryable is True
    assert (await _sub_row(ws, endpoint))[3] == PUSH_DISABLE_AFTER_FAILURES - 1
    assert (await _sub_row(ws, endpoint))[2] is None
    # A success in between starts the count again.
    await attempt(None)
    assert (await _sub_row(ws, endpoint))[3] == 0
    for _ in range(PUSH_DISABLE_AFTER_FAILURES - 1):
        with pytest.raises(SendError):
            await attempt(busy)
    assert (await _sub_row(ws, endpoint))[2] is None
    with pytest.raises(SendError) as last:
        await attempt(busy)
    assert last.value.retryable is False  # it is off now: do not try again
    assert (await _sub_row(ws, endpoint))[2] is not None
    # Off means nothing further is sent to it.
    with pytest.raises(SendError):
        await attempt(None)
    assert len(push.sent) == 1


async def test_a_rejected_request_is_not_retried_but_counts(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    endpoint, _, _ = await _subscribe(client, ops)
    await _mention(client, ws, ops_id)
    push = FakeWebPushClient(
        fail_next=[PushError("push service answered 400", retryable=False, status_code=400)]
    )
    await _dispatch(ws, push)
    assert [i[1] for i in await _push_items(ws)] == ["failed"]
    row = await _sub_row(ws, endpoint)
    assert (row[3], row[2]) == (1, None)


# ------------------------------------------------------------------------------ AC5


async def test_a_push_is_refused_when_the_member_left_or_the_device_moved(
    client: httpx.AsyncClient, ws: Workspace, push_keys: None
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    gone = await ws.add_member(Role.OPS)
    gone_id = await member_id(ws, gone)
    moved_endpoint, _, _ = await _subscribe(client, ops)
    left_endpoint, _, _ = await _subscribe(client, gone)
    await _mention(client, ws, ops_id)
    await _mention(client, ws, gone_id)
    assert len(await _push_items(ws)) == 2
    # The first device is now someone else's browser; the second member was removed.
    await _subscribe(client, ws.headers(), moved_endpoint)
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE memberships SET status = 'disabled' WHERE user_id = :u"), {"u": gone_id}
        )
    push = FakeWebPushClient()
    sender = PushDeliverySender(ws.sessions, push)
    reasons = set()
    for item in await _push_items(ws):
        with pytest.raises(SendError) as refused:
            await sender.send(ctx_for(ws), NOTIFICATION_PUSH_KIND, item[0], idempotency_key=item[2])
        assert refused.value.retryable is False
        reasons.add(str(refused.value))
    assert reasons == {"push_device_moved", "member_inactive"}
    # Through the dispatcher both fail for good and nothing is sent.
    report = await _dispatch(ws, push)
    assert push.sent == []
    assert report.failed >= 2
    assert {i[1] for i in await _push_items(ws)} == {"failed"}
    assert (await _sub_row(ws, left_endpoint))[3] == 0  # refusing is not the device's failure
    assert (await _sub_row(ws, moved_endpoint))[2] is None


async def test_another_workspaces_notifications_never_reach_a_device(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory, push_keys: None
) -> None:
    other = await make_workspace()
    other_device, _, _ = await _subscribe(client, other.headers())
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await _subscribe(client, ops)
    await _mention(client, ws, ops_id)
    push = FakeWebPushClient()
    await _dispatch(ws, push)
    await _dispatch(other, push)
    assert other_device not in [t.endpoint for t, _ in push.sent]
    assert len(push.sent) == 1
    assert await _push_items(other) == []
