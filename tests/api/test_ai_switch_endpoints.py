"""AI-only endpoints answer 409 `ai_feature_disabled` while their feature is off (ADR 0080);
permission checks come first. Renamed routes (ADR 0081) exist and the old paths are gone."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_ai_feature_service, get_current_user
from app.core.ai_features import AIFeature
from app.core.constants import Role
from app.core.exceptions import PROBLEM_MEDIA_TYPE
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from tests.ai_switches import StubFeatures

API = "/api/v1"
ID = str(uuid.uuid4())

# (feature, method, path, body)
AI_ONLY: list[tuple[AIFeature, str, str, dict[str, Any] | None]] = [
    (AIFeature.DOCUMENT_READING, "POST", f"/documents/{ID}/extract", None),
    (AIFeature.DOCUMENT_CHECK, "POST", f"/shipments/{ID}/ai-check", None),
    (AIFeature.SMART_INBOX, "POST", f"/inbox/threads/{ID}/draft-reply", {"instruction": "Thank"}),
    (AIFeature.SMART_INBOX, "POST", f"/orders/requirements/{ID}/analyse", None),
    (AIFeature.COLLECTIONS, "POST", f"/inbox/messages/{ID}/suggest-payment", None),
    (AIFeature.FREIGHT_QUOTES, "POST", f"/freight-quotes/{ID}/parse-reply", {"message_id": ID}),
    (AIFeature.PURSER, "POST", "/purser/conversations", {}),
    (AIFeature.PURSER, "POST", f"/purser/conversations/{ID}/messages", {"content": "Hi"}),
    (AIFeature.SKILLS, "POST", f"/skills/{ID}/versions/1/evaluate", None),
    # Reading a buyer's PO (ADR 0136); typing it stays open.
    (
        AIFeature.DOCUMENT_READING,
        "POST",
        f"/orders/sales-orders/{ID}/buyer-pos/extract",
        {"document_id": str(ID)},
    ),
    (AIFeature.DOCUMENT_READING, "POST", f"/inspections/{ID}/read-coa", None),
]


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


def as_(app: FastAPI, role: Role, off: set[AIFeature]) -> StubFeatures:
    features = StubFeatures(off=off)
    app.dependency_overrides[get_current_user] = lambda: user(role)
    app.dependency_overrides[get_ai_feature_service] = lambda: features
    return features


@pytest.mark.parametrize(("feature", "method", "path", "body"), AI_ONLY)
async def test_ai_only_endpoint_is_turned_off(
    app: FastAPI,
    client: httpx.AsyncClient,
    feature: AIFeature,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    features = as_(app, Role.OWNER, {feature})
    r = await client.request(method, API + path, json=body)
    assert r.status_code == 409, r.text
    assert r.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
    problem = r.json()
    assert problem["details"] == {
        "code": "ai_feature_disabled",
        "feature": feature.value,
        "reason": "feature_off_for_workspace",
    }
    assert "turned off" in problem["detail"]
    assert features.asked == [feature]


async def test_permission_is_checked_before_the_switch(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    features = as_(app, Role.VIEWER, set(AIFeature))
    r = await client.post(f"{API}/inbox/threads/{ID}/draft-reply", json={"instruction": "x"})
    assert r.status_code == 403
    assert features.asked == []


def test_ai_only_routes_document_the_conflict() -> None:
    from app.main import create_app

    spec = create_app().openapi()
    for _, method, path, _ in AI_ONLY:
        templated = next(
            p
            for p in spec["paths"]
            if p.startswith(API)
            and len(p.split("/")) == len((API + path).split("/"))
            and all(
                a == b or a.startswith("{")
                for a, b in zip(p.split("/"), (API + path).split("/"), strict=True)
            )
        )
        assert "409" in spec["paths"][templated][method.lower()]["responses"]


# ---------------------------------------------------------------- renamed routes (ADR 0081)

RENAMED = [
    ("POST", "/sales-orders/{id}/shipments", "/orders/sales-orders/{sales_order_id}/shipments"),
    ("POST", "/shipments/{id}/checks", "/shipments/{shipment_id}/check-runs"),
    ("POST", "/shipments/{id}/check", "/shipments/{shipment_id}/ai-check"),
    ("POST", "/checks/run", "/check-runs"),
    (
        "POST",
        "/discrepancies/{id}/correction-request",
        "/discrepancies/{discrepancy_id}/request-correction",
    ),
    ("POST", "/inbox/threads/{id}/reply-draft", "/inbox/threads/{thread_id}/draft-reply"),
    (
        "POST",
        "/inbox/messages/{id}/payment-advice",
        "/inbox/messages/{message_id}/suggest-payment",
    ),
    (
        "POST",
        "/orders/requirements/{id}/quotation-draft",
        "/orders/requirements/{requirement_id}/draft-quotation",
    ),
    (
        "POST",
        "/orders/sales-orders/{id}/proforma",
        "/orders/sales-orders/{sales_order_id}/issue-proforma",
    ),
    (
        "POST",
        "/freight-quotes/{id}/booking-request",
        "/freight-quotes/{freight_quote_id}/request-booking",
    ),
    ("GET", "/realisation", "/realisations"),
    ("POST", "/realisation/{id}/stages", "/realisations/{realisation_id}/stages"),
]


@pytest.mark.parametrize(("method", "old", "new"), RENAMED)
async def test_old_path_is_gone_and_new_path_exists(
    app: FastAPI, client: httpx.AsyncClient, method: str, old: str, new: str
) -> None:
    as_(app, Role.OWNER, set())
    r = await client.request(method, API + old.replace("{id}", ID), json={})
    assert r.status_code == 404, (old, r.status_code)
    spec = app.openapi()
    assert method.lower() in spec["paths"][API + new]


def test_path_parameters_follow_resource_names() -> None:
    from app.main import create_app

    paths = create_app().openapi()["paths"]
    for old in (
        "{lc_id}",
        "{generated_id}",
        "{template_id}",
        "{view_id}",
        "{pack_id}",
        "{suggestion_id}",
        "{run_id}",
        "{rule_id}",
        "{quote_id}",
        "{record_id}",
        "{item_id}",
    ):
        assert not [p for p in paths if old in p], old
    assert f"{API}/letters-of-credit/{{letter_of_credit_id}}" in paths
    assert f"{API}/freight-quotes/{{freight_quote_id}}" in paths
    assert f"{API}/outbox/{{outbox_item_id}}/undo" in paths
    # #318: `claims` is now a resource of its own, so `{claim_id}` is its resource name again.
    assert f"{API}/claims/{{claim_id}}" in paths
