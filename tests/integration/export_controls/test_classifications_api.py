"""Export-control classifications of a product (PRD-14; #115, ADR 0284) through the API: the regime
comes from the workspace's packs, the code has the regime's shape, not listed reads as EAR99, one
live classification per regime, the review-due filter, permissions, tenant isolation, audit and
events, If-Match and idempotency. Regimes are synthetic (tests/services/export_controls/regimes.py):
no real pack states one yet."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from tests.integration.conftest import Workspace
from tests.services.export_controls.regimes import DEFAULT, LIST_VERSION, use_regimes
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

API = "/api/v1"
PRODUCTS = f"{API}/products"
NOW = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)  # 11:30 in Asia/Kolkata, the same day


@pytest.fixture(autouse=True)
def _regimes(monkeypatch: pytest.MonkeyPatch) -> None:
    use_regimes(monkeypatch, DEFAULT)


def with_fake_uploads(app: FastAPI) -> FastAPI:
    """Fake storage, queue and scanner for document uploads (evidence, licences, statements)."""
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    return with_fake_uploads(app)


def ok(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return {} if status == 204 else r.json()


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    return details.get("code") if isinstance(details, dict) else None


def match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def enable(client: httpx.AsyncClient, ws: Workspace, *codes: str) -> None:
    ok(
        await client.put(
            f"{API}/workspace/country-packs", json={"codes": list(codes)}, headers=ws.headers()
        )
    )


async def product(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body = {
        "sku": f"ENC-{uuid.uuid4().hex[:6]}",
        "name": "Synthetic encryption module",
        "category": "other",
        "unit": "C62",
        **kw,
    }
    data: dict[str, Any] = ok(await client.post(PRODUCTS, json=body, headers=ws.headers()), 201)
    return data


async def upload(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (
                "classification.pdf",
                pdf([[f"Synthetic classification ruling {uuid.uuid4()}"]]),
                "application/pdf",
            )
        },
        data={"document_type_code": "CI"},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    return str(r.json()["id"])


def url(product_id: str, classification_id: str | None = None) -> str:
    base = f"{PRODUCTS}/{product_id}/export-controls"
    return f"{base}/{classification_id}" if classification_id else base


def body(**kw: Any) -> dict[str, Any]:
    return {
        "regime": "EAR",
        "code": "5A002",
        "not_listed": False,
        "method": "advisor",
        "evidence_document_id": None,
        "review_on": "2027-12-01",
        "notes": None,
        **kw,
    }


async def classify(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(url(product_id), json=body(**kw), headers=headers or ws.headers())


async def events(ws: Workspace, subject_id: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list(
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(subject_id))
                )
            ).scalars()
        )


async def audits(ws: Workspace, subject_id: str) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list(
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.subject_id == uuid.UUID(subject_id))
                )
            ).scalars()
        )


def of_type(rows: list[DomainEvent], kind: str) -> list[DomainEvent]:
    return [e for e in rows if e.type == kind]


# ---------------------------------------------------------------- AC1


async def test_ac1_classify_a_product_ear_5a002(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    evidence = await upload(client, ws)
    r = await classify(client, ws, p["id"], evidence_document_id=evidence, notes="Per advisor")
    made = ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert (made["regime"], made["code"], made["not_listed"]) == ("EAR", "5A002", False)
    assert made["regime_name"] == "Export Administration Regulations"
    assert made["list_version"] == LIST_VERSION
    assert made["display_code"] == "5A002"
    assert made["fact_status"] == "verified"
    assert made["method"] == "advisor"
    assert made["evidence_document_id"] == evidence
    assert made["review_on"] == "2027-12-01"
    assert made["classified_by"] == str(ws.owner_id)
    listed = ok(await client.get(url(p["id"]), headers=ws.headers()))
    assert [c["id"] for c in listed["items"]] == [made["id"]]
    assert listed["items"][0]["display_code"] == "5A002"


async def test_ac1_a_code_not_matching_the_pattern_is_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    for bad in ("5Z002", "ABC", "5A0021", "??"):
        r = await classify(client, ws, p["id"], code=bad)
        assert (r.status_code, code(r)) == (422, "export_control_code_invalid"), bad
    assert ok(await client.get(url(p["id"]), headers=ws.headers()))["items"] == []


async def test_ac1_an_unknown_regime_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    # EAR is stated by the US pack, which this workspace (home IN) hasn't enabled.
    r = await classify(client, ws, p["id"])
    assert (r.status_code, code(r)) == (422, "export_control_regime_unknown")
    await enable(client, ws, "US")
    for regime in ("XYZ", "not a regime", "JP_ETCO"):
        r = await classify(client, ws, p["id"], regime=regime, code="1(1)")
        assert (r.status_code, code(r)) == (422, "export_control_regime_unknown"), regime
    ok(await classify(client, ws, p["id"], regime="ear"), 201)


async def test_ac1_the_products_origin_pack_counts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    japanese = await product(client, ws, origin_country="JP")
    made = ok(await classify(client, ws, japanese["id"], regime="JP_ETCO", code="2(1)"), 201)
    assert made["fact_status"] == "to_verify"
    other = await product(client, ws)
    r = await classify(client, ws, other["id"], regime="JP_ETCO", code="2(1)")
    assert (r.status_code, code(r)) == (422, "export_control_regime_unknown")


async def test_an_unknown_evidence_document_is_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    r = await classify(client, ws, p["id"], evidence_document_id=str(uuid.uuid4()))
    assert (r.status_code, code(r)) == (422, "document_not_found")


# ---------------------------------------------------------------- AC2


async def test_ac2_not_listed_reads_back_ear99(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"], code=None, not_listed=True), 201)
    assert (made["code"], made["not_listed"], made["display_code"]) == (None, True, "EAR99")
    listed = ok(await client.get(url(p["id"]), headers=ws.headers()))
    assert listed["items"][0]["display_code"] == "EAR99"


async def test_ac2_ear99_given_as_the_code_is_stored_as_not_listed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"], code="EAR99"), 201)
    assert (made["code"], made["not_listed"], made["display_code"]) == (None, True, "EAR99")


async def test_ac2_not_listed_with_a_code_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    r = await classify(client, ws, p["id"], code="5A002", not_listed=True)
    assert (r.status_code, code(r)) == (422, "export_control_code_invalid")
    r = await classify(client, ws, p["id"], code=None, not_listed=False)
    assert (r.status_code, code(r)) == (422, "export_control_code_invalid")


# ---------------------------------------------------------------- AC3


async def test_ac3_a_second_live_classification_for_the_regime_is_409(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    first = ok(await classify(client, ws, p["id"]), 201)
    r = await classify(client, ws, p["id"], code=None, not_listed=True)
    assert (r.status_code, code(r)) == (409, "classification_exists")
    # Another regime is fine; after archiving, the regime can be classified again.
    rev_a = ok(await classify(client, ws, p["id"], regime="REV_A", code="1A001"), 201)
    ok(
        await client.delete(url(p["id"], first["id"]), headers=match(ws.headers(), 1)),
        204,
    )
    again = ok(await classify(client, ws, p["id"], code=None, not_listed=True), 201)
    live = ok(await client.get(url(p["id"]), headers=ws.headers()))["items"]
    assert {c["id"] for c in live} == {again["id"], rev_a["id"]}
    everything = ok(
        await client.get(url(p["id"]), params={"include_archived": True}, headers=ws.headers())
    )["items"]
    archived = next(c for c in everything if c["id"] == first["id"])
    assert archived["archived_at"] is not None


# ---------------------------------------------------------------- AC6


async def test_ac6_review_due_lists_classifications_due_within_30_days(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    with clock.frozen_at(NOW):
        due_last_day = ok(await classify(client, ws, p["id"], review_on="2027-01-02"), 201)
        overdue = ok(
            await classify(
                client, ws, p["id"], regime="REV_A", code="1A001", review_on="2026-11-01"
            ),
            201,
        )
        ok(
            await classify(
                client, ws, p["id"], regime="REV_B", code="1A001", review_on="2027-01-03"
            ),
            201,
        )
        ok(await classify(client, ws, p["id"], regime="REV_C", code="1A001", review_on=None), 201)
        due = ok(await client.get(url(p["id"]), params={"review_due": True}, headers=ws.headers()))[
            "items"
        ]
        everything = ok(await client.get(url(p["id"]), headers=ws.headers()))["items"]
    assert {c["id"] for c in due} == {due_last_day["id"], overdue["id"]}
    assert len(everything) == 4


# ---------------------------------------------------------------- changes and archive


async def test_patch_changes_the_code_with_if_match_and_records_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"], list_version="CCL 2025 (older)"), 201)
    target = url(p["id"], made["id"])
    r = await client.patch(target, json={"code": "5A992"}, headers=ws.headers())
    assert r.status_code == 428, r.text
    r = await client.patch(target, json={"code": "5A992"}, headers=match(ws.headers(), 9))
    assert r.status_code == 412, r.text
    r = await client.patch(target, json={"code": "nope"}, headers=match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (422, "export_control_code_invalid")
    r = await client.patch(target, json={"code": "5A992"}, headers=match(ws.headers(), 1))
    changed = ok(r)
    assert r.headers["etag"] == 'W/"2"'
    # A new code is judged against the list version in force.
    assert (changed["code"], changed["list_version"], changed["version"]) == (
        "5A992",
        LIST_VERSION,
        2,
    )
    changed = ok(
        await client.patch(target, json={"not_listed": True}, headers=match(ws.headers(), 2))
    )
    assert (changed["code"], changed["display_code"]) == (None, "EAR99")
    changed = ok(
        await client.patch(
            target, json={"review_on": None, "notes": "Rechecked"}, headers=match(ws.headers(), 3)
        )
    )
    assert (changed["review_on"], changed["notes"], changed["version"]) == (None, "Rechecked", 4)
    r = await client.patch(target, json={"not_listed": False}, headers=match(ws.headers(), 4))
    assert (r.status_code, code(r)) == (422, "export_control_code_invalid")
    r = await client.patch(target, json={"method": None}, headers=match(ws.headers(), 4))
    assert (r.status_code, code(r)) == (422, "value_required")
    # Nothing new: no version bump.
    same = ok(
        await client.patch(target, json={"notes": "Rechecked"}, headers=match(ws.headers(), 4))
    )
    assert same["version"] == 4

    ok(await client.delete(target, headers=match(ws.headers(), 4)), 204)
    r = await client.patch(target, json={"notes": "x"}, headers=match(ws.headers(), 5))
    assert (r.status_code, code(r)) == (409, "subject_archived")

    product_events = await events(ws, p["id"])
    for kind, count in (
        ("product.export_control.classified", 1),
        ("product.export_control.changed", 3),
        ("product.export_control.archived", 1),
    ):
        assert len(of_type(product_events, kind)) == count, kind
    classified = of_type(product_events, "product.export_control.classified")[0]
    assert classified.payload["classification_id"] == made["id"]
    trail = await audits(ws, p["id"])
    assert any(f"export_control.{made['id']}.code" in (a.changes or {}) for a in trail), (
        "the code change is audited on the product"
    )
    assert {a.action for a in trail} >= {"create", "update", "archive"}


async def test_a_classification_of_another_product_is_404(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    other = await product(client, ws)
    made = ok(await classify(client, ws, p["id"]), 201)
    r = await client.patch(
        url(other["id"], made["id"]), json={"notes": "x"}, headers=match(ws.headers(), 1)
    )
    assert r.status_code == 404, r.text
    assert (await client.get(url(str(uuid.uuid4())), headers=ws.headers())).status_code == 404


# ---------------------------------------------------------------- AC7


async def test_ac7_master_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"]), 201)
    for role in (Role.VIEWER, Role.FINANCE):
        headers = await ws.add_member(role)
        assert (await client.get(url(p["id"]), headers=headers)).status_code == 200
        r = await classify(client, ws, p["id"], headers=headers, regime="REV_A", code="1A001")
        assert r.status_code == 403, (role, r.text)
        r = await client.patch(
            url(p["id"], made["id"]), json={"notes": "x"}, headers=match(headers, 1)
        )
        assert r.status_code == 403, role
        r = await client.delete(url(p["id"], made["id"]), headers=match(headers, 1))
        assert r.status_code == 403, role
        # Archived records are for workspace admins.
        r = await client.get(url(p["id"]), params={"include_archived": True}, headers=headers)
        assert r.status_code == 403, role
    ops = await ws.add_member(Role.OPERATIONS)
    ok(await classify(client, ws, p["id"], headers=ops, regime="REV_A", code="1A001"), 201)


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await enable(client, ws, "US")
    await enable(client, other_ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"]), 201)
    foreign = other_ws.headers()
    assert (await client.get(url(p["id"]), headers=foreign)).status_code == 404
    r = await classify(client, other_ws, p["id"], headers=foreign)
    assert r.status_code == 404, r.text
    r = await client.patch(url(p["id"], made["id"]), json={"notes": "x"}, headers=match(foreign, 1))
    assert r.status_code == 404, r.text
    r = await client.delete(url(p["id"], made["id"]), headers=match(foreign, 1))
    assert r.status_code == 404, r.text
    # Their own product can't take our evidence document either.
    theirs = await product(client, other_ws)
    evidence = await upload(client, ws)
    r = await classify(client, other_ws, theirs["id"], evidence_document_id=evidence)
    assert (r.status_code, code(r)) == (422, "document_not_found")
    assert ok(await client.get(url(p["id"]), headers=ws.headers()))["items"][0]["version"] == 1


async def test_ac7_idempotency_key_replays_the_create(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"ec-{uuid.uuid4()}"}
    first = ok(await classify(client, ws, p["id"], headers=headers), 201)
    again = ok(await classify(client, ws, p["id"], headers=headers), 201)
    assert again["id"] == first["id"]
    assert len(ok(await client.get(url(p["id"]), headers=ws.headers()))["items"]) == 1
    assert len(of_type(await events(ws, p["id"]), "product.export_control.classified")) == 1
    r = await classify(client, ws, p["id"], headers=headers, code="5A992")
    assert r.status_code == 409, r.text


async def test_an_archived_product_takes_no_classification(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    ok(await client.delete(f"{PRODUCTS}/{p['id']}", headers=match(ws.headers(), 1)), 204)
    r = await classify(client, ws, p["id"])
    assert (r.status_code, code(r)) == (409, "subject_archived")


async def test_patch_with_list_version_null_takes_the_list_version_in_force(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await enable(client, ws, "US")
    p = await product(client, ws)
    made = ok(await classify(client, ws, p["id"], list_version="CCL 2025 (older)"), 201)
    target = url(p["id"], made["id"])
    # A new code with `list_version: null` is judged against the list in force, not the old one.
    changed = ok(
        await client.patch(
            target, json={"code": "5A992", "list_version": None}, headers=match(ws.headers(), 1)
        )
    )
    assert (changed["code"], changed["list_version"]) == ("5A992", LIST_VERSION)
    # An explicit list version with the new code is kept; null alone goes back to the one in force.
    changed = ok(
        await client.patch(
            target,
            json={"code": "5A002", "list_version": "CCL 2025 (older)"},
            headers=match(ws.headers(), 2),
        )
    )
    assert changed["list_version"] == "CCL 2025 (older)"
    changed = ok(
        await client.patch(target, json={"list_version": None}, headers=match(ws.headers(), 3))
    )
    assert (changed["code"], changed["list_version"], changed["version"]) == (
        "5A002",
        LIST_VERSION,
        4,
    )
