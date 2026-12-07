"""`create_organization` (ADR 0457): the Clerk adapter against the recorded Backend API shape
(`POST /organizations`, operation `CreateOrganization`) and the fake."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.clients.auth.base import DirectoryError
from app.clients.auth.clerk import ClerkOrganizationDirectory
from app.clients.auth.fake import FakeOrganizationDirectory

SUB = "user_2xSynthetic"
META: dict[str, object] = {
    "country": "HK",
    "base_currency": "HKD",
    "trade_roles": ["trader", "importer"],
    "eximflow_tenant_id": "0192f0c4-9b1e-7c3a-8d2e-5a6b7c8d9e0f",
}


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


async def create(directory: Any) -> str:
    result: str = await directory.create_organization(
        name="Harbour Lane Trading Ltd", created_by=SUB, public_metadata=META
    )
    return result


async def test_posts_exactly_name_created_by_and_public_metadata() -> None:
    directory, seen = clerk(
        lambda r: httpx.Response(
            200,
            json={
                "object": "organization",
                "id": "org_2yAbCdEf",
                "name": "Harbour Lane Trading Ltd",
                "public_metadata": META,
                "created_by": SUB,
            },
        )
    )
    assert await create(directory) == "org_2yAbCdEf"
    (request,) = seen
    assert request.method == "POST"
    assert request.url == "https://api.clerk.test/v1/organizations"
    assert request.headers["Authorization"] == "Bearer sk_test_synthetic"
    assert json.loads(request.content) == {
        "name": "Harbour Lane Trading Ltd",
        "created_by": SUB,
        "public_metadata": META,
    }


@pytest.mark.parametrize("status", [429, 500, 502, 503])
async def test_rate_limit_and_server_errors_are_retryable(status: int) -> None:
    directory, _ = clerk(lambda r: httpx.Response(status, json={"errors": []}))
    with pytest.raises(DirectoryError) as exc:
        await create(directory)
    assert exc.value.retryable is True


async def test_network_error_is_retryable() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    directory, _ = clerk(boom)
    with pytest.raises(DirectoryError) as exc:
        await create(directory)
    assert exc.value.retryable is True


@pytest.mark.parametrize("status", [400, 402, 403, 404, 422])
async def test_client_errors_are_refusals(status: int) -> None:
    directory, _ = clerk(
        lambda r: httpx.Response(
            status, json={"errors": [{"code": "form_param_invalid", "message": "x"}]}
        )
    )
    with pytest.raises(DirectoryError) as exc:
        await create(directory)
    assert exc.value.retryable is False
    assert "form_param_invalid" in str(exc.value)


@pytest.mark.parametrize("payload", [{}, {"id": ""}, {"id": 42}, {"object": "organization"}])
async def test_an_answer_without_an_id_is_a_refusal(payload: dict[str, Any]) -> None:
    directory, _ = clerk(lambda r: httpx.Response(200, json=payload))
    with pytest.raises(DirectoryError) as exc:
        await create(directory)
    assert exc.value.retryable is False


async def test_fake_records_organizations_fails_on_demand_and_calls_back() -> None:
    fake = FakeOrganizationDirectory()
    fake.fail_next = DirectoryError("down", retryable=True)
    with pytest.raises(DirectoryError):
        await create(fake)
    assert fake.organizations == {}

    seen: list[tuple[str, dict[str, object]]] = []

    async def during(org_id: str, body: dict[str, object]) -> None:
        assert org_id in fake.organizations  # visible to the callback, as in Clerk
        seen.append((org_id, body))

    fake.on_create_organization = during
    org_id = await create(fake)
    assert org_id.startswith("org_fake_")
    assert fake.organizations[org_id] == {
        "name": "Harbour Lane Trading Ltd",
        "created_by": SUB,
        "public_metadata": META,
    }
    assert seen == [(org_id, fake.organizations[org_id])]
    assert await create(fake) != org_id
