"""Rule-pack, check and LC endpoints with services replaced (hermetic: no database)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_check_service,
    get_current_user,
    get_letter_of_credit_service,
    get_rule_pack_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.rules.requirements import ShipmentFacts, required_documents
from app.rules.starter import starter_snapshots
from app.schemas.auth import CurrentUser
from app.schemas.rule_pack import PackUsed, RequiredDocumentsPreview


class FakeRulePacks:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def preview(self, facts: ShipmentFacts) -> RequiredDocumentsPreview:
        packs = starter_snapshots()
        return RequiredDocumentsPreview(
            source="starter",
            packs=[
                PackUsed(code=p.pack_code, jurisdiction=p.jurisdiction, version_no=1) for p in packs
            ],
            documents=required_documents(facts, packs),
        )

    async def update(self, pack_id: uuid.UUID, body: Any, *, expected_version: int) -> Any:
        self.calls.append(("update", expected_version))
        raise AssertionError("not reached without If-Match")


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


@pytest.fixture
def fake(app: FastAPI) -> FakeRulePacks:
    service = FakeRulePacks()
    app.dependency_overrides[get_rule_pack_service] = lambda: service
    app.dependency_overrides[get_check_service] = lambda: object()
    app.dependency_overrides[get_letter_of_credit_service] = lambda: object()
    app.dependency_overrides[get_current_user] = lambda: user(Role.OWNER)
    return service


async def test_preview_returns_documents_with_reasons(
    client: httpx.AsyncClient, fake: FakeRulePacks
) -> None:
    facts = {"origin_country": "IN", "destination_country": "US", "hs_codes": ["7318.15"]}
    r = await client.post("/api/v1/required-documents/preview", json={"facts": facts})
    assert r.status_code == 200
    body = r.json()
    isf = next(d for d in body["documents"] if d["document_type_code"] == "ISF")
    assert isf["provider"] == "buyer"
    assert isf["reasons"][0]["rule_key"] == "us.isf"


async def test_put_without_if_match_is_428(client: httpx.AsyncClient, fake: FakeRulePacks) -> None:
    body = {"name": "x", "jurisdiction": "_global", "rules": []}
    r = await client.put(f"/api/v1/rule-packs/{uuid.uuid4()}", json=body)
    assert r.status_code == 428
    assert fake.calls == []


@pytest.mark.parametrize(
    ("method", "path", "role"),
    [
        ("post", "/api/v1/rule-packs/install-starter", Role.OPS),
        ("post", "/api/v1/check-rules/install-starter", Role.OPS),
        ("post", "/api/v1/check-runs", Role.VIEWER),
        ("post", "/api/v1/letters-of-credit", Role.FINANCE),
        ("post", f"/api/v1/discrepancies/{uuid.uuid4()}/accept", Role.VIEWER),
        ("post", f"/api/v1/rule-suggestions/{uuid.uuid4()}/accept", Role.OPS),
    ],
)
async def test_permissions(
    app: FastAPI, client: httpx.AsyncClient, fake: FakeRulePacks, method: str, path: str, role: Role
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)
    r = await client.request(method.upper(), path, json={})
    assert r.status_code == 403


async def test_unauthenticated_is_401(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/required-documents/preview", json={"facts": {}})
    assert r.status_code == 401
