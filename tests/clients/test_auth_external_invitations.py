"""Application-level external invitations (ADR 0450): the Clerk adapter (recorded shapes), the
fake and the outbox sender. An outside person is invited to the application, never to an
organization, so accepting can never make them a member."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.clients.auth.base import (
    DirectoryError,
    DirectoryMembership,
    DirectoryUser,
    UserInvitationRequest,
)
from app.clients.auth.clerk import ClerkOrganizationDirectory
from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.auth.sender import OrganizationActionSender
from app.clients.channels.base import SendError
from app.clients.messaging.factory import build_action_senders
from app.core import copy
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv
from app.core.tenancy import TenantContext

TENANT = "0193a4c2-6c1e-7b7a-9d1e-1f2a3b4c5d6e"
OTHER_TENANT = "0193a4c2-6c1e-7b7a-9d1e-ffffffffffff"
EMAIL = "ops@harbourline-cha.example"
KEY = "external-user:7d1c:invite:1"
EXTERNAL_USER = "7d1c0000-0000-7000-8000-000000000001"
REDIRECT = "https://app.example.test/portal/accept"
INVITE = "auth.external_invitation.create"
REVOKE = "auth.external_invitation.revoke"
ORG_KEYS = {"role", "organization_id", "inviter_user_id", "private_metadata", "template_slug"}

Handler = Callable[[httpx.Request], httpx.Response]


def clerk(handler: Handler) -> tuple[ClerkOrganizationDirectory, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return (
        ClerkOrganizationDirectory(
            "sk_test_synthetic",
            base_url="https://api.clerk.test/v1",
            transport=httpx.MockTransport(_handle),
        ),
        seen,
    )


def routes(
    *,
    users: list[Any] | None = None,
    pending: list[Any] | None = None,
    created: dict[str, Any] | None = None,
) -> Handler:
    """Clerk as recorded: `GET /users` and `GET /invitations` answer arrays, the POST an
    `Invitation`."""

    def handle(request: httpx.Request) -> httpx.Response:
        match (request.method, request.url.path):
            case ("GET", "/v1/users"):
                return httpx.Response(200, json=users or [])
            case ("GET", "/v1/invitations"):
                return httpx.Response(200, json=pending or [])
            case ("POST", "/v1/invitations"):
                return httpx.Response(
                    200,
                    json=created or {"object": "invitation", "id": "inv_2abc", "status": "pending"},
                )
        return httpx.Response(500)

    return handle


def request(**kw: Any) -> UserInvitationRequest:
    base: dict[str, Any] = {
        "email": EMAIL,
        "tenant_id": TENANT,
        "external_user_id": EXTERNAL_USER,
        "invitation_key": KEY,
        "redirect_url": REDIRECT,
        "expires_in_days": 14,
    }
    return UserInvitationRequest(**{**base, **kw})


def metadata(*, key: str = KEY, tenant: str = TENANT) -> dict[str, str]:
    return {
        "eximflow_kind": "external",
        "eximflow_tenant_id": tenant,
        "eximflow_external_user_id": EXTERNAL_USER,
        "eximflow_invitation_key": key,
    }


def ctx(tenant: str = TENANT) -> TenantContext:
    return TenantContext(tenant_id=uuid.UUID(tenant), actor_type=ActorType.SYSTEM)


def payload(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "email": EMAIL,
        "external_user_id": EXTERNAL_USER,
        "redirect_url": REDIRECT,
        "expires_in_days": 14,
        "summary": f"Invite {EMAIL} (customs broker)",
    }
    return {**base, **kw}


def assert_no_org_path(seen: list[httpx.Request]) -> None:
    for sent in seen:
        assert "/organizations" not in sent.url.path
        if sent.content:
            assert not ORG_KEYS & set(json.loads(sent.content))


# ---------------------------------------------------------------- AC1


async def test_ac1_create_posts_an_application_invitation_never_an_org_one() -> None:
    directory, seen = clerk(routes())
    result = await directory.create_user_invitation(request())

    assert (result.external_id, result.status, result.existing_user_subject) == (
        "inv_2abc",
        "pending",
        None,
    )
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/v1/users"),
        ("GET", "/v1/invitations"),
        ("POST", "/v1/invitations"),
    ]
    assert dict(seen[0].url.params) == {"email_address": EMAIL, "limit": "1"}
    assert dict(seen[1].url.params) == {"email_address": EMAIL, "status": "pending"}
    assert all(r.headers["Authorization"] == "Bearer sk_test_synthetic" for r in seen)
    assert json.loads(seen[2].content) == {
        "email_address": EMAIL,
        "public_metadata": metadata(),
        "notify": True,
        "ignore_existing": True,
        "redirect_url": REDIRECT,
        "expires_in_days": 14,
    }
    assert not seen[0].content
    assert not seen[1].content
    assert_no_org_path(seen)


async def test_ac1_optional_fields_are_sent_only_when_set() -> None:
    directory, seen = clerk(routes())
    await directory.create_user_invitation(request(redirect_url=None, expires_in_days=None))
    assert json.loads(seen[-1].content) == {
        "email_address": EMAIL,
        "public_metadata": metadata(),
        "notify": True,
        "ignore_existing": True,
    }


async def test_ac1_an_answer_without_an_id_is_refused() -> None:
    directory, _ = clerk(routes(created={"object": "invitation", "status": "pending"}))
    with pytest.raises(DirectoryError, match="without an invitation id") as err:
        await directory.create_user_invitation(request())
    assert err.value.retryable is False


async def test_ac1_non_object_list_items_are_ignored() -> None:
    """`_call_list` keeps only objects; junk in an array never matches or crashes."""
    directory, seen = clerk(routes(users=["user_x", 3, None], pending=["inv_x", 1]))
    result = await directory.create_user_invitation(request())
    assert result.status == "pending"
    assert [r.method for r in seen] == ["GET", "GET", "POST"]


# ---------------------------------------------------------------- AC2


async def test_ac2_existing_user_gets_no_invitation() -> None:
    directory, seen = clerk(
        routes(users=[{"object": "user", "id": "user_9x", "email_addresses": []}])
    )
    result = await directory.create_user_invitation(request())
    assert (result.external_id, result.status, result.existing_user_subject) == (
        None,
        "existing_user",
        "user_9x",
    )
    assert [(r.method, r.url.path) for r in seen] == [("GET", "/v1/users")]


async def test_ac2_existing_user_without_an_id_is_refused() -> None:
    directory, seen = clerk(routes(users=[{"object": "user"}]))
    with pytest.raises(DirectoryError) as err:
        await directory.create_user_invitation(request())
    assert err.value.retryable is False
    assert [r.method for r in seen] == ["GET"]


async def test_ac2_sender_existing_user_has_no_provider_id() -> None:
    directory, seen = clerk(routes(users=[{"object": "user", "id": "user_9x"}]))
    sent = await OrganizationActionSender(directory).send(
        ctx(), INVITE, payload(), idempotency_key=KEY
    )
    assert (sent.provider, sent.provider_message_id) == (None, None)
    assert [r.method for r in seen] == ["GET"]

    fake = FakeOrganizationDirectory()
    fake.users["user_9x"] = DirectoryUser(subject="user_9x", email=EMAIL)
    via_fake = await OrganizationActionSender(fake).send(
        ctx(), INVITE, payload(), idempotency_key=KEY
    )
    assert via_fake.provider_message_id is None
    assert fake.user_invitations == {}


# ---------------------------------------------------------------- AC3


@pytest.mark.parametrize(
    ("pending", "posted", "expected"),
    [
        # The same outbox item retried after a timeout: reuse it, no second email.
        (
            [{"id": "inv_2abc", "status": "pending", "public_metadata": metadata()}],
            False,
            "inv_2abc",
        ),
        # A resend (#173 bumps the key): a new invitation.
        (
            [{"id": "inv_old", "status": "pending", "public_metadata": metadata(key="k:invite:0")}],
            True,
            "inv_new",
        ),
        # Another workspace invited the same address first: ours is separate.
        (
            [
                {
                    "id": "inv_other",
                    "status": "pending",
                    "public_metadata": metadata(tenant=OTHER_TENANT),
                }
            ],
            True,
            "inv_new",
        ),
        # Not one of ours at all (no metadata).
        ([{"id": "inv_plain", "status": "pending"}], True, "inv_new"),
    ],
    ids=["retry", "resend", "other-tenant", "foreign"],
)
async def test_ac3_retry_reuses_and_resend_creates(
    pending: list[dict[str, Any]], posted: bool, expected: str
) -> None:
    directory, seen = clerk(routes(pending=pending, created={"id": "inv_new", "status": "pending"}))
    result = await directory.create_user_invitation(request())
    assert (result.external_id, result.status) == (expected, "pending")
    methods = [(r.method, r.url.path) for r in seen]
    assert (("POST", "/v1/invitations") in methods) is posted
    assert len(methods) == (3 if posted else 2)


async def test_ac3_fake_is_idempotent_per_key() -> None:
    fake = FakeOrganizationDirectory()
    first = await fake.create_user_invitation(request())
    retry = await fake.create_user_invitation(request())
    resend = await fake.create_user_invitation(
        request(invitation_key="external-user:7d1c:invite:2")
    )
    other = await fake.create_user_invitation(request(tenant_id=OTHER_TENANT))

    assert first.external_id == retry.external_id
    assert first.external_id is not None
    assert first.external_id.startswith("inv_fake_")
    assert len(first.external_id) == len("inv_fake_") + 6
    assert len({first.external_id, resend.external_id, other.external_id}) == 3
    assert {first.status, resend.status, other.status} == {"pending"}
    assert len(fake.user_invitations) == 3


async def test_ac3_fake_honours_fail_next() -> None:
    fake = FakeOrganizationDirectory()
    fake.fail_next = DirectoryError("down", retryable=True)
    with pytest.raises(DirectoryError):
        await fake.create_user_invitation(request())
    assert fake.user_invitations == {}
    fake.fail_next = DirectoryError("refused", retryable=False)
    with pytest.raises(DirectoryError):
        await fake.revoke_user_invitation("inv_fake_000001")
    assert fake.revoked_user_invitations == []
    assert (await fake.create_user_invitation(request())).status == "pending"


# ---------------------------------------------------------------- AC4


async def test_ac4_revoke_and_error_mapping() -> None:
    # Revoke: one POST, no body, the id as one path segment.
    directory, seen = clerk(lambda r: httpx.Response(200, json={"id": "inv_1", "revoked": True}))
    await directory.revoke_user_invitation("inv_1")
    await directory.revoke_user_invitation("../organizations/x?y=1")
    assert (seen[0].method, seen[0].url.path) == ("POST", "/v1/invitations/inv_1/revoke")
    assert not seen[0].content
    assert seen[1].url.raw_path == b"/v1/invitations/..%2Forganizations%2Fx%3Fy%3D1/revoke"
    assert_no_org_path(seen[:1])

    # Already gone: done.
    gone, _ = clerk(
        lambda r: httpx.Response(404, json={"errors": [{"code": "resource_not_found"}]})
    )
    await gone.revoke_user_invitation("inv_1")

    # The documented 400 (no longer active): refused for good, the code and never the message.
    refused, _ = clerk(
        lambda r: httpx.Response(
            400,
            json={"errors": [{"code": "revoke_not_allowed", "message": f"{EMAIL} accepted"}]},
        )
    )
    with pytest.raises(DirectoryError) as err:
        await refused.revoke_user_invitation("inv_1")
    assert err.value.retryable is False
    assert str(err.value) == "clerk refused: revoke_not_allowed"
    assert EMAIL not in str(err.value)


def failing_at(step: int, failure: Callable[[], httpx.Response]) -> Handler:
    """Clerk answers normally until the `step`-th request of the create sequence (0-2)."""
    calls = {"n": 0}
    normal = routes()

    def handle(request: httpx.Request) -> httpx.Response:
        index = calls["n"]
        calls["n"] += 1
        return failure() if index == step else normal(request)

    return handle


def _network() -> httpx.Response:
    raise httpx.ConnectError("down")


@pytest.mark.parametrize("step", [0, 1, 2], ids=["users", "invitations", "post"])
@pytest.mark.parametrize(
    ("failure", "retryable"),
    [
        (
            lambda: httpx.Response(
                400, json={"errors": [{"code": "form_param_invalid", "message": EMAIL}]}
            ),
            False,
        ),
        (lambda: httpx.Response(403, json={"errors": [{"code": "forbidden"}]}), False),
        (lambda: httpx.Response(422, json={"errors": [{"code": "form_param_invalid"}]}), False),
        (lambda: httpx.Response(429, headers={"Retry-After": "30"}), True),
        (lambda: httpx.Response(502), True),
        (_network, True),
    ],
    ids=["400", "403", "422", "429", "502", "network"],
)
async def test_ac4_create_maps_errors_at_every_call(
    step: int, failure: Callable[[], httpx.Response], retryable: bool
) -> None:
    directory, seen = clerk(failing_at(step, failure))
    with pytest.raises(DirectoryError) as err:
        await directory.create_user_invitation(request())
    assert err.value.retryable is retryable
    assert EMAIL not in str(err.value)
    assert len(seen) == step + 1  # nothing after the failed call


async def test_ac4_a_404_on_a_lookup_is_an_error_not_an_empty_list() -> None:
    """Only revoke tolerates a missing record; a lookup that 404s is refused, never read as
    "no user" (which would invite an existing user)."""
    directory, seen = clerk(lambda r: httpx.Response(404, json={"errors": [{"code": "not_found"}]}))
    with pytest.raises(DirectoryError) as err:
        await directory.create_user_invitation(request())
    assert err.value.retryable is False
    assert len(seen) == 1


# ---------------------------------------------------------------- AC5


async def test_ac5_fake_never_touches_org_state() -> None:
    fake = FakeOrganizationDirectory()
    fake.users["user_seed"] = DirectoryUser(subject="user_seed", email="Known.Broker@Example.TEST")
    created = await fake.create_user_invitation(request())
    assert created.external_id is not None
    await fake.revoke_user_invitation(created.external_id)
    known = await fake.create_user_invitation(request(email="known.broker@example.test"))
    shouted = await fake.create_user_invitation(request(email="KNOWN.BROKER@EXAMPLE.TEST"))

    assert list(fake.user_invitations) == [created.external_id]
    assert fake.user_invitations[created.external_id] == request()
    assert fake.revoked_user_invitations == [created.external_id]
    for answer in (known, shouted):
        assert (answer.external_id, answer.status, answer.existing_user_subject) == (
            None,
            "existing_user",
            "user_seed",
        )
    # The organization path's state stays untouched.
    assert fake.invitations == {}
    assert fake.memberships == {}
    assert fake.revoked == []
    assert fake.removed == []


async def test_ac5_fake_membership_seed_is_not_an_existing_user() -> None:
    """Only `users` decides "existing user"; a membership entry never does."""
    fake = FakeOrganizationDirectory()
    fake.memberships[("org_x", "user_y")] = DirectoryMembership(
        org_external_id="org_x", user_subject="user_y", role="org:member"
    )
    assert (await fake.create_user_invitation(request())).status == "pending"


# ---------------------------------------------------------------- AC6


async def test_ac6_sender_carries_out_external_kinds() -> None:
    fake = FakeOrganizationDirectory()
    sender = OrganizationActionSender(fake)
    assert {INVITE, REVOKE} <= sender.kinds

    sent = await sender.send(ctx(), INVITE, payload(), idempotency_key=KEY)
    assert sent.provider is None
    assert sent.provider_message_id is not None
    stored = fake.user_invitations[sent.provider_message_id]
    assert stored == request()

    # A retry of the same item reuses the invitation.
    again = await sender.send(ctx(), INVITE, payload(), idempotency_key=KEY)
    assert again.provider_message_id == sent.provider_message_id

    revoked = await sender.send(
        ctx(),
        REVOKE,
        {"external_id": sent.provider_message_id, "summary": "x"},
        idempotency_key="r1",
    )
    assert revoked.provider_message_id == sent.provider_message_id
    assert fake.revoked_user_invitations == [sent.provider_message_id]
    assert (fake.invitations, fake.revoked, fake.removed) == ({}, [], [])

    # The factory wires both kinds with the test settings.
    settings = Settings(
        _env_file=None, app_env=AppEnv.TEST, messaging_provider="fake", mailer_provider="none"
    )  # type: ignore[call-arg]
    actions = build_action_senders(settings)
    assert isinstance(actions[INVITE], OrganizationActionSender)
    assert isinstance(actions[REVOKE], OrganizationActionSender)

    assert copy.OUTBOX_KIND_LABELS[INVITE] == "Invite an outside person"
    assert copy.OUTBOX_KIND_LABELS[REVOKE] == "Withdraw an outside person's invitation"


async def test_ac6_sender_ignores_payload_tenant() -> None:
    fake = FakeOrganizationDirectory()
    sender = OrganizationActionSender(fake)
    forged = payload(tenant_id=OTHER_TENANT, invitation_key="forged-key", role="admin")
    sent = await sender.send(ctx(TENANT), INVITE, forged, idempotency_key=KEY)
    assert sent.provider_message_id is not None
    stored = fake.user_invitations[sent.provider_message_id]
    assert (stored.tenant_id, stored.invitation_key) == (TENANT, KEY)

    # Through Clerk too: the metadata carries the context's tenant and the item's key.
    directory, seen = clerk(routes())
    await OrganizationActionSender(directory).send(ctx(TENANT), INVITE, forged, idempotency_key=KEY)
    body = json.loads(seen[-1].content)
    assert body["public_metadata"] == metadata()
    assert "role" not in body


@pytest.mark.parametrize(
    ("kind", "bad"),
    [
        (INVITE, {"external_user_id": EXTERNAL_USER}),  # no email
        (INVITE, {"email": EMAIL}),  # no external user
        (INVITE, payload(expires_in_days=0)),
        (INVITE, payload(expires_in_days=366)),
        (INVITE, payload(email=["a@b.test"])),
        (REVOKE, {"summary": "x"}),
        (REVOKE, {"external_id": 7}),
    ],
)
async def test_ac6_malformed_payload_is_not_retried(kind: str, bad: dict[str, Any]) -> None:
    fake = FakeOrganizationDirectory()
    with pytest.raises(SendError) as err:
        await OrganizationActionSender(fake).send(ctx(), kind, bad, idempotency_key=KEY)
    assert err.value.retryable is False
    assert (fake.user_invitations, fake.revoked_user_invitations) == ({}, [])


@pytest.mark.parametrize("retryable", [True, False])
async def test_ac6_directory_errors_keep_their_retryability(retryable: bool) -> None:
    fake = FakeOrganizationDirectory()
    sender = OrganizationActionSender(fake)
    fake.fail_next = DirectoryError("clerk 502", retryable=retryable)
    with pytest.raises(SendError) as create:
        await sender.send(ctx(), INVITE, payload(), idempotency_key=KEY)
    assert create.value.retryable is retryable
    fake.fail_next = DirectoryError("clerk 502", retryable=retryable)
    with pytest.raises(SendError) as revoke:
        await sender.send(ctx(), REVOKE, {"external_id": "inv_1"}, idempotency_key="r")
    assert revoke.value.retryable is retryable
