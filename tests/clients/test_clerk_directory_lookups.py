"""Directory lookups for just-in-time provisioning (ADR 0262): the Clerk adapter against recorded
Backend API shapes (`GET /users/{id}`, `GET /organizations/{id}/memberships?user_id=`) and the
fake."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.clients.auth.base import DirectoryError, DirectoryMembership, DirectoryUser
from app.clients.auth.clerk import ClerkOrganizationDirectory
from app.clients.auth.fake import FakeOrganizationDirectory

SUB = "user_2xSynthetic"
ORG = "org_2ySynthetic"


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


def email_json(id_: str, address: str, status: str = "verified") -> dict[str, Any]:
    """A trimmed `EmailAddress` object as Clerk's Backend API returns it."""
    return {
        "id": id_,
        "object": "email_address",
        "email_address": address,
        "verification": {"status": status, "strategy": "email_code"},
    }


def user_json(**kw: Any) -> dict[str, Any]:
    """A trimmed `User` object as Clerk's Backend API returns it."""
    base: dict[str, Any] = {
        "id": SUB,
        "object": "user",
        "first_name": "Asha",
        "last_name": "Rao",
        "primary_email_address_id": "idn_primary",
        "email_addresses": [
            email_json("idn_other", "old@example.test"),
            email_json("idn_primary", "Asha@Example.TEST"),
        ],
    }
    return {**base, **kw}


def membership_json(user_id: str = SUB, org_id: str = ORG, **kw: Any) -> dict[str, Any]:
    """A trimmed `OrganizationMembership` object as Clerk's Backend API returns it."""
    base: dict[str, Any] = {
        "id": "orgmem_1",
        "object": "organization_membership",
        "role": "org:admin",
        "permissions": [],
        "public_metadata": {},
        "organization": {"id": org_id, "object": "organization", "created_by": "user_creator"},
        "public_user_data": {"user_id": user_id, "identifier": "asha@example.test"},
        "created_at": 1,
        "updated_at": 1,
    }
    return {**base, **kw}


def listing(*items: dict[str, Any]) -> dict[str, Any]:
    return {"data": list(items), "total_count": len(items)}


def timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("synthetic timeout", request=request)


# ---------------------------------------------------------------- get_user


async def test_get_user_reads_the_primary_email_lowercased_and_the_names() -> None:
    directory, seen = clerk(lambda r: httpx.Response(200, json=user_json()))
    found = await directory.get_user(SUB)
    assert found == DirectoryUser(
        subject=SUB, email="asha@example.test", first_name="Asha", last_name="Rao"
    )
    (sent,) = seen
    assert (sent.method, sent.url.path) == ("GET", f"/v1/users/{SUB}")
    assert sent.headers["Authorization"] == "Bearer sk_test_synthetic"


async def test_get_user_without_a_primary_takes_the_first_email_like_the_webhook() -> None:
    directory, _ = clerk(
        lambda r: httpx.Response(
            200, json=user_json(primary_email_address_id=None, first_name=None, last_name="")
        )
    )
    found = await directory.get_user(SUB)
    assert found is not None
    assert (found.email, found.first_name, found.last_name) == ("old@example.test", None, None)


async def test_get_user_without_a_primary_never_takes_an_unverified_email() -> None:
    emails = [
        email_json("idn_1", "unverified@example.test", status="unverified"),
        {"id": "idn_2", "object": "email_address", "email_address": "nostatus@example.test"},
        email_json("idn_3", "Verified@Example.test"),
    ]
    directory, _ = clerk(
        lambda r: httpx.Response(
            200, json=user_json(primary_email_address_id=None, email_addresses=emails)
        )
    )
    found = await directory.get_user(SUB)
    assert found is not None
    assert found.email == "verified@example.test"


async def test_get_user_without_a_primary_or_a_verified_email_is_none() -> None:
    emails = [email_json("idn_1", "a@example.test", status="unverified")]
    directory, _ = clerk(
        lambda r: httpx.Response(
            200, json=user_json(primary_email_address_id="idn_gone", email_addresses=emails)
        )
    )
    assert await directory.get_user(SUB) is None


async def test_get_user_without_any_email_is_none() -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json=user_json(email_addresses=[])))
    assert await directory.get_user(SUB) is None


async def test_get_user_answer_for_another_user_is_none() -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json=user_json(id="user_someone_else")))
    assert await directory.get_user(SUB) is None


async def test_get_user_404_is_none() -> None:
    body = {"errors": [{"code": "resource_not_found", "message": "not found"}]}
    directory, _ = clerk(lambda r: httpx.Response(404, json=body))
    assert await directory.get_user(SUB) is None


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_get_user_overload_or_5xx_is_a_retryable_error(status: int) -> None:
    directory, _ = clerk(lambda r: httpx.Response(status))
    with pytest.raises(DirectoryError) as caught:
        await directory.get_user(SUB)
    assert caught.value.retryable


async def test_get_user_timeout_is_a_retryable_error() -> None:
    directory, _ = clerk(timeout)
    with pytest.raises(DirectoryError) as caught:
        await directory.get_user(SUB)
    assert caught.value.retryable


async def test_get_user_refusal_is_a_permanent_error() -> None:
    body = {"errors": [{"code": "authorization_invalid", "message": "bad key"}]}
    directory, _ = clerk(lambda r: httpx.Response(401, json=body))
    with pytest.raises(DirectoryError, match="authorization_invalid") as caught:
        await directory.get_user(SUB)
    assert not caught.value.retryable


async def test_get_user_keeps_the_id_in_one_path_segment() -> None:
    directory, seen = clerk(lambda r: httpx.Response(404))
    assert await directory.get_user("../organizations/x") is None
    assert seen[0].url.raw_path == b"/v1/users/..%2Forganizations%2Fx"


# ---------------------------------------------------------------- get_membership


async def test_get_membership_filters_by_user_and_returns_role_and_creator() -> None:
    directory, seen = clerk(lambda r: httpx.Response(200, json=listing(membership_json())))
    found = await directory.get_membership(ORG, SUB)
    assert found == DirectoryMembership(
        org_external_id=ORG, user_subject=SUB, role="org:admin", org_created_by="user_creator"
    )
    (sent,) = seen
    assert (sent.method, sent.url.path) == ("GET", f"/v1/organizations/{ORG}/memberships")
    assert sent.url.params.get_list("user_id") == [SUB]
    assert sent.headers["Authorization"] == "Bearer sk_test_synthetic"


async def test_get_membership_empty_list_is_none() -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json=listing()))
    assert await directory.get_membership(ORG, SUB) is None


async def test_get_membership_ignores_other_users_and_other_orgs() -> None:
    items = listing(membership_json(user_id="user_other"), membership_json(org_id="org_other"))
    directory, _ = clerk(lambda r: httpx.Response(200, json=items))
    assert await directory.get_membership(ORG, SUB) is None


async def test_get_membership_picks_the_exact_user_among_several() -> None:
    items = listing(
        membership_json(user_id="user_other", role="org:admin"),
        membership_json(role="org:member"),
    )
    directory, _ = clerk(lambda r: httpx.Response(200, json=items))
    found = await directory.get_membership(ORG, SUB)
    assert found is not None
    assert (found.user_subject, found.role) == (SUB, "org:member")


async def test_get_membership_without_creator_is_none_creator() -> None:
    item = membership_json()
    item["organization"] = {"id": ORG, "object": "organization"}
    directory, _ = clerk(lambda r: httpx.Response(200, json=listing(item)))
    found = await directory.get_membership(ORG, SUB)
    assert found is not None
    assert found.org_created_by is None


async def test_get_membership_without_the_organization_is_none() -> None:
    # The answer must name the organization asked about: nothing is assumed.
    no_org = membership_json()
    del no_org["organization"]
    no_id = membership_json()
    no_id["organization"] = {"object": "organization", "created_by": "user_creator"}
    for item in (no_org, no_id):
        directory, _ = clerk(lambda r, item=item: httpx.Response(200, json=listing(item)))
        assert await directory.get_membership(ORG, SUB) is None


async def test_get_membership_unknown_org_404_is_none() -> None:
    directory, _ = clerk(lambda r: httpx.Response(404, json={"errors": []}))
    assert await directory.get_membership(ORG, SUB) is None


@pytest.mark.parametrize("status", [429, 500, 502])
async def test_get_membership_overload_or_5xx_is_a_retryable_error(status: int) -> None:
    directory, _ = clerk(lambda r: httpx.Response(status))
    with pytest.raises(DirectoryError) as caught:
        await directory.get_membership(ORG, SUB)
    assert caught.value.retryable


async def test_get_membership_timeout_is_a_retryable_error() -> None:
    directory, _ = clerk(timeout)
    with pytest.raises(DirectoryError) as caught:
        await directory.get_membership(ORG, SUB)
    assert caught.value.retryable


async def test_get_membership_malformed_answer_is_none() -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json={"data": "nope"}))
    assert await directory.get_membership(ORG, SUB) is None


# ---------------------------------------------------------------- fake


async def test_fake_answers_what_was_seeded_and_records_every_lookup() -> None:
    fake = FakeOrganizationDirectory()
    user = DirectoryUser(subject=SUB, email="asha@example.test")
    member = DirectoryMembership(org_external_id=ORG, user_subject=SUB, role="org:member")
    fake.users[SUB] = user
    fake.memberships[(ORG, SUB)] = member
    assert await fake.get_user(SUB) == user
    assert await fake.get_user("user_unknown") is None
    assert await fake.get_membership(ORG, SUB) == member
    assert await fake.get_membership("org_other", SUB) is None
    assert fake.lookups == [
        ("user", SUB),
        ("user", "user_unknown"),
        ("membership", ORG, SUB),
        ("membership", "org_other", SUB),
    ]


async def test_fake_fails_once_when_told() -> None:
    fake = FakeOrganizationDirectory()
    fake.fail_next = DirectoryError("down", retryable=True)
    with pytest.raises(DirectoryError):
        await fake.get_membership(ORG, SUB)
    assert await fake.get_membership(ORG, SUB) is None
