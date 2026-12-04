"""Organization directory port: the Clerk adapter (recorded shapes), the fake and the outbox
sender (ADR 0077)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from app.clients.auth.base import DirectoryError, InvitationRequest
from app.clients.auth.clerk import ClerkOrganizationDirectory
from app.clients.auth.factory import build_organization_directory
from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.auth.sender import OrganizationActionSender
from app.clients.channels.base import SendError
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv
from app.core.tenancy import TenantContext

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)


def clerk(handler: Any) -> tuple[ClerkOrganizationDirectory, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result: httpx.Response = handler(request)
        return result

    return (
        ClerkOrganizationDirectory(
            "sk_test_synthetic",
            base_url="https://api.clerk.test/v1",
            transport=httpx.MockTransport(_handle),
        ),
        seen,
    )


def request(**kw: Any) -> InvitationRequest:
    base: dict[str, Any] = {
        "org_external_id": "org_synth",
        "email": "asha@example.test",
        "invitation_id": "inv-1",
        "inviter_subject": "user_owner",
        "redirect_url": "https://app.example.test/invite",
        "expires_in_days": 7,
    }
    return InvitationRequest(**{**base, **kw})


async def test_create_posts_a_member_invitation_and_returns_its_id() -> None:
    directory, seen = clerk(
        lambda r: httpx.Response(200, json={"id": "orginv_1", "status": "pending"})
    )
    result = await directory.create_invitation(request())
    assert (result.external_id, result.status) == ("orginv_1", "pending")
    sent = seen[0]
    assert sent.method == "POST"
    assert sent.url.path == "/v1/organizations/org_synth/invitations"
    assert sent.headers["Authorization"] == "Bearer sk_test_synthetic"
    body = json.loads(sent.content)
    # Our roles never travel to Clerk (ADR 0009 §2).
    assert body["role"] == "org:member"
    assert body["email_address"] == "asha@example.test"
    assert body["inviter_user_id"] == "user_owner"
    assert body["public_metadata"] == {"eximflow_invitation_id": "inv-1"}
    assert body["redirect_url"] == "https://app.example.test/invite"
    # Documented: 1-365 days, Clerk's default is 30; we send ours.
    assert body["expires_in_days"] == 7


async def test_create_without_optional_fields() -> None:
    directory, seen = clerk(lambda r: httpx.Response(200, json={"id": "orginv_2"}))
    await directory.create_invitation(
        request(inviter_subject=None, redirect_url=None, expires_in_days=None)
    )
    body = json.loads(seen[0].content)
    assert "inviter_user_id" not in body
    assert "redirect_url" not in body
    assert "expires_in_days" not in body


@pytest.mark.parametrize(
    ("status", "retryable"), [(400, False), (403, False), (422, False), (429, True), (502, True)]
)
async def test_errors_say_whether_to_retry(status: int, retryable: bool) -> None:
    directory, _ = clerk(
        lambda r: httpx.Response(status, json={"errors": [{"code": "duplicate_record"}]})
    )
    with pytest.raises(DirectoryError) as err:
        await directory.create_invitation(request())
    assert err.value.retryable is retryable


async def test_refusal_carries_the_code_not_the_message() -> None:
    directory, _ = clerk(
        lambda r: httpx.Response(
            400, json={"errors": [{"code": "already_a_member", "message": "asha@... is"}]}
        )
    )
    with pytest.raises(DirectoryError, match="already_a_member"):
        await directory.create_invitation(request())


async def test_unreachable_is_retryable() -> None:
    def boom(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    directory, _ = clerk(boom)
    with pytest.raises(DirectoryError) as err:
        await directory.create_invitation(request())
    assert err.value.retryable


async def test_answer_without_id_is_refused() -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json={}))
    with pytest.raises(DirectoryError):
        await directory.create_invitation(request())


async def test_revoke_without_a_requesting_user_sends_an_empty_body() -> None:
    """`requesting_user_id` is optional on revoke (e.g. a revoke by a system process)."""
    directory, seen = clerk(lambda r: httpx.Response(200, json={"id": "orginv_1"}))
    await directory.revoke_invitation("org_synth", "orginv_1", requesting_subject=None)
    assert seen[0].method == "POST"
    assert json.loads(seen[0].content) == {}


async def test_remove_membership_surfaces_refusals() -> None:
    directory, _ = clerk(lambda r: httpx.Response(403, json={"errors": [{"code": "forbidden"}]}))
    with pytest.raises(DirectoryError, match="forbidden") as err:
        await directory.remove_membership("org_synth", "user_x")
    assert err.value.retryable is False


async def test_revoke_and_remove_tolerate_missing_records() -> None:
    directory, seen = clerk(lambda r: httpx.Response(404, json={"errors": []}))
    await directory.revoke_invitation("org_synth", "orginv_1", requesting_subject="user_owner")
    await directory.remove_membership("org_synth", "user_x")
    assert seen[0].url.path == "/v1/organizations/org_synth/invitations/orginv_1/revoke"
    assert json.loads(seen[0].content) == {"requesting_user_id": "user_owner"}
    assert (seen[1].method, seen[1].url.path) == (
        "DELETE",
        "/v1/organizations/org_synth/memberships/user_x",
    )


async def test_fake_is_idempotent_per_invitation_and_can_fail() -> None:
    fake = FakeOrganizationDirectory()
    a = await fake.create_invitation(request())
    b = await fake.create_invitation(request())
    assert a.external_id == b.external_id
    fake.fail_next = DirectoryError("down", retryable=True)
    with pytest.raises(DirectoryError):
        await fake.revoke_invitation("org", a.external_id, requesting_subject=None)
    await fake.revoke_invitation("org", a.external_id, requesting_subject=None)
    await fake.remove_membership("org", "user_x")
    assert fake.revoked == [a.external_id]
    assert fake.removed == [("org", "user_x")]


async def test_sender_carries_out_each_kind() -> None:
    fake = FakeOrganizationDirectory()
    sender = OrganizationActionSender(fake)
    assert sender.kinds == {
        "auth.invitation.create", "auth.invitation.revoke", "auth.membership.remove",
        "auth.external_invitation.create", "auth.external_invitation.revoke",
    }  # fmt: skip
    sent = await sender.send(
        CTX, "auth.invitation.create", request().model_dump(), idempotency_key="k1"
    )
    assert sent.provider_message_id in fake.invitations
    revoked = await sender.send(
        CTX,
        "auth.invitation.revoke",
        {"org_external_id": "org_synth", "external_id": "orginv_9", "summary": "x"},
        idempotency_key="k2",
    )
    assert revoked.provider_message_id == "orginv_9"
    await sender.send(
        CTX,
        "auth.membership.remove",
        {"org_external_id": "org_synth", "user_subject": "user_x"},
        idempotency_key="k3",
    )
    assert fake.removed == [("org_synth", "user_x")]


async def test_sender_maps_errors() -> None:
    fake = FakeOrganizationDirectory()
    sender = OrganizationActionSender(fake)
    with pytest.raises(SendError) as bad:
        await sender.send(CTX, "auth.invitation.create", {"email": "x"}, idempotency_key="k")
    assert bad.value.retryable is False
    fake.fail_next = DirectoryError("down", retryable=True)
    with pytest.raises(SendError) as down:
        await sender.send(
            CTX, "auth.invitation.create", request().model_dump(), idempotency_key="k"
        )
    assert down.value.retryable is True
    with pytest.raises(SendError):
        await sender.send(CTX, "auth.unknown", {}, idempotency_key="k")


def test_factory_picks_clerk_with_a_secret_key_and_the_fake_in_test() -> None:
    base: dict[str, Any] = {"_env_file": None, "app_env": AppEnv.TEST}
    assert isinstance(build_organization_directory(Settings(**base)), FakeOrganizationDirectory)
    clerk_settings = Settings(**base, clerk_secret_key="sk_test_x", auth_provider="clerk")
    assert isinstance(build_organization_directory(clerk_settings), ClerkOrganizationDirectory)
    assert build_organization_directory(Settings(**base, auth_provider="oidc")) is None
