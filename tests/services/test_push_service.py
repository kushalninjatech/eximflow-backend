"""Push text and preferences, with no database: nothing on a lock screen names money, a party or a
document (AC4), the defaults (AC2) and push being off without keys (AC6). ADR 0432."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.config import AppEnv, Settings
from app.core.constants import ActorType
from app.core.record_constants import (
    NOTIFICATION_PUSH_KIND,
    PUSH_BY_DEFAULT,
    NotificationChannel,
    NotificationKind,
)
from app.core.tenancy import TenantContext
from app.models.notification import NotificationPreference
from app.models.push_subscription import PushSubscription
from app.schemas.push import PushSubscriptionCreate, PushSubscriptionDelete
from app.services.notification_prefs import push_enabled
from app.services.push_service import PushService, enqueue_pushes, push_payload, push_text

CURRENCY_WORD = re.compile(r"\b(USD|EUR|GBP|INR|AED|CNY|JPY|SGD|rupees?|dollars?|euros?)\b", re.I)
CURRENCY_SIGN = re.compile(r"[$€£¥₹]")
# Document numbers look like INV-2026-0042, PO/12/345, SO0042 or a bare run of digits.
DOCUMENT_NUMBER = re.compile(r"\d|[A-Z]{2,}[-/]\w+")


def test_there_is_one_push_text_per_notification_kind() -> None:
    assert set(copy.NOTIFICATION_PUSH_TEXT) == {k.value for k in NotificationKind}


@pytest.mark.parametrize("kind", list(NotificationKind))
def test_push_text_has_no_amounts_party_names_or_document_numbers(kind: NotificationKind) -> None:
    title, body = push_text(kind)
    for text in (title, body):
        assert text
        assert text.strip() == text
        assert "{" not in text  # no template placeholder left to fill
        assert "}" not in text
        assert not CURRENCY_WORD.search(text)
        assert not CURRENCY_SIGN.search(text)
        assert not DOCUMENT_NUMBER.search(text)
    # The text is fixed per kind: nothing a record or a party could change.
    assert (title, body) == push_text(kind.value)


@pytest.mark.parametrize("kind", list(NotificationKind))
def test_the_outbox_payload_is_title_body_url_and_our_own_ids(kind: NotificationKind) -> None:
    sub_id, note_id = uuid.uuid4(), uuid.uuid4()
    payload = push_payload(kind=kind, subscription_id=sub_id, notification_id=note_id)
    assert set(payload) == {"title", "body", "url", "subscription_id", "notification_id", "summary"}
    assert payload["url"].startswith("/")
    assert not payload["url"].startswith("//")
    assert payload["subscription_id"] == str(sub_id)
    # No keys and no endpoint ever go into the outbox.
    assert not {"endpoint", "p256dh", "auth", "keys"} & set(payload)
    assert payload["body"] == push_text(kind)[1]


def _pref(channels: dict[str, Any]) -> NotificationPreference:
    return NotificationPreference(
        tenant_id=uuid.uuid4(), user_id=uuid.uuid4(), channels=channels, daily_digest=False
    )


def test_push_is_on_by_default_only_for_the_four_kinds_someone_waits_on() -> None:
    assert {
        NotificationKind.APPROVAL_WAITING,
        NotificationKind.CUTOFF_NEAR,
        NotificationKind.PAYMENT_OVERDUE,
        NotificationKind.MENTION,
    } == PUSH_BY_DEFAULT
    for kind in NotificationKind:
        assert push_enabled(None, kind) is (kind in PUSH_BY_DEFAULT)
        assert push_enabled(_pref({}), kind) is (kind in PUSH_BY_DEFAULT)
    assert NotificationChannel.PUSH.value == "push"


def test_a_members_choice_overrides_the_default_and_only_for_that_kind() -> None:
    pref = _pref(
        {
            "mention": {"in_app": True, "email": False, "push": False},
            "task_assigned": {"in_app": True, "email": True, "push": True},
            # Saved before push existed: no `push` key, so the default stands.
            "cutoff_near": {"in_app": True, "email": False},
            "payment_overdue": {"in_app": True, "email": False, "push": "yes"},
        }
    )
    assert push_enabled(pref, NotificationKind.MENTION) is False
    assert push_enabled(pref, NotificationKind.TASK_ASSIGNED) is True
    assert push_enabled(pref, NotificationKind.CUTOFF_NEAR) is True
    assert push_enabled(pref, NotificationKind.PAYMENT_OVERDUE) is True  # not a bool: default
    assert push_enabled(pref, NotificationKind.EXPORT_READY) is False


def _service(**settings: Any) -> PushService:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    config = Settings(_env_file=None, app_env=AppEnv.TEST, **settings)  # type: ignore[call-arg]
    none = cast(Any, None)
    return PushService(ctx, uuid.uuid4(), none, none, none, config)


def test_without_vapid_keys_the_config_says_off_and_gives_no_key() -> None:
    config = _service().config()
    assert config.enabled is False
    assert config.public_key is None
    # A public key alone, without the private key, is not "on" either.
    assert _service(web_push_vapid_public_key="BPub").config().enabled is False


def test_with_vapid_keys_the_config_gives_the_public_key_only() -> None:
    config = _service(
        web_push_vapid_public_key="BPublicKey",
        web_push_vapid_private_key="private-key-never-shown",
        web_push_subject="mailto:ops@example.test",
    ).config()
    assert config.enabled is True
    assert config.public_key == "BPublicKey"
    assert "private" not in config.model_dump_json()


def test_subscription_input_must_be_an_https_endpoint_with_keys() -> None:
    ok = PushSubscriptionCreate.model_validate(
        {"endpoint": "https://push.example.test/x", "keys": {"p256dh": "k", "auth": "a"}}
    )
    assert ok.user_agent is None
    for bad in ("http://push.example.test/x", "javascript:alert(1)", "", "x" * 2001):
        with pytest.raises(ValidationError):
            PushSubscriptionCreate.model_validate(
                {"endpoint": bad, "keys": {"p256dh": "k", "auth": "a"}}
            )
        with pytest.raises(ValidationError):
            PushSubscriptionDelete.model_validate({"endpoint": bad})
    with pytest.raises(ValidationError):
        PushSubscriptionCreate.model_validate(
            {"endpoint": "https://push.example.test/x", "keys": {"p256dh": "k"}}
        )


class _Outbox:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    async def enqueue(self, **kw: Any) -> None:
        self.items.append(kw)


@pytest.mark.asyncio
async def test_one_outbox_item_per_active_subscription_keyed_by_notification_and_device() -> None:
    tenant, note = uuid.uuid4(), uuid.uuid4()
    subs = [
        PushSubscription(
            id=uuid.uuid4(),
            tenant_id=tenant,
            user_id=uuid.uuid4(),
            endpoint=f"https://p/{i}",
            p256dh="k",
            auth="a",
        )
        for i in range(2)
    ]
    outbox = _Outbox()
    now = datetime(2026, 12, 6, tzinfo=UTC)
    queued = await enqueue_pushes(
        cast(Any, outbox),
        tenant_id=tenant,
        kind=NotificationKind.APPROVAL_WAITING,
        notification_id=note,
        subscriptions=subs,
        now=now,
    )
    assert queued == 2
    assert [i["kind"] for i in outbox.items] == [NOTIFICATION_PUSH_KIND] * 2
    assert {i["idempotency_key"] for i in outbox.items} == {
        f"notification-push:{note}:{s.id}" for s in subs
    }
    assert all(i["subject_id"] == note and i["now"] == now for i in outbox.items)
    # No devices, nothing queued.
    outbox.items.clear()
    assert (
        await enqueue_pushes(
            cast(Any, outbox),
            tenant_id=tenant,
            kind=NotificationKind.MENTION,
            notification_id=note,
            subscriptions=[],
            now=now,
        )
        == 0
    )
    assert outbox.items == []
