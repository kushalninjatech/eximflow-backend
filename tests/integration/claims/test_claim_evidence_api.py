"""Claim evidence over HTTP (ADR 0378, CLM-02): files attached to a claim with their kind and a
note, stored as documents; existing documents linked without a copy; the survey report pointing
at one of the claim's evidence files; unlinking keeps the document; tenant isolation and
permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.config import get_settings
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.claim import Claim, ClaimEvidence
from app.models.document import Document
from app.repositories.claim import ClaimRepository
from tests.integration.claims.support import (
    CLAIMS,
    a_shipment,
    buyer,
    code,
    create,
    patch,
    timeline,
)
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, ok
from tests.integration.platform_access.support import create_role, member_with_role
from tests.synthetic_documents import image, pdf

DOCUMENTS = f"{API}/documents"
DOCX = b"PK\x03\x04" + b"\x00" * 64  # a zip container: not a type documents take


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


async def attach(
    client: httpx.AsyncClient,
    claim: dict[str, Any],
    headers: dict[str, str],
    *,
    data: bytes | None = None,
    filename: str = "survey-SGS-2611.pdf",
    content_type: str = "application/pdf",
    **form: str,
) -> httpx.Response:
    fields = {"kind": "survey_report", **form}
    files = None if data is None else {"file": (filename, data, content_type)}
    return await client.post(
        f"{CLAIMS}/{claim['id']}/evidence", data=fields, files=files, headers=headers
    )


async def documents_in(ws: Workspace) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(Document))).scalar_one())


async def evidence_rows(ws: Workspace, claim_id: str) -> list[ClaimEvidence]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(ClaimEvidence).where(ClaimEvidence.claim_id == uuid.UUID(claim_id))
        )
        return list(rows.scalars().all())


# ---------------------------------------------------------------- AC1


async def test_ac1_a_survey_report_is_stored_as_a_document_and_listed_on_the_claim(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    data = pdf()
    r = await attach(client, claim, ws.headers(), data=data, note="Joint survey at Hamburg")
    made = ok(r, 201)
    assert made["kind"] == "survey_report"
    assert made["file_name"] == "survey-SGS-2611.pdf"
    assert made["size_bytes"] == len(data)
    assert made["content_type"] == "application/pdf"
    assert made["note"] == "Joint survey at Hamburg"
    assert made["uploaded_by_name"]
    assert made["uploaded_at"]

    # The file is a document like any other: it can be read back through the documents API.
    doc = ok(await client.get(f"{DOCUMENTS}/{made['document_id']}", headers=ws.headers()))
    assert doc["original_filename"] == "survey-SGS-2611.pdf"
    assert doc["size_bytes"] == len(data)

    detail = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers()))
    assert [e["id"] for e in detail["evidence"]] == [made["id"]]
    assert detail["evidence"][0]["document_id"] == made["document_id"]
    assert detail["evidence_count"] == 1
    assert (await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers())).json()[
        "version"
    ] == claim["version"]
    listed = ok(await client.get(CLAIMS, headers=ws.headers()))
    assert [c["evidence_count"] for c in listed["items"]] == [1]

    # A second file (a photo) increments the count; the timeline, audit and events record both.
    photo = await attach(
        client,
        claim,
        ws.headers(),
        data=image("JPEG"),
        filename="damage-1.jpg",
        kind="photo",
        content_type="image/jpeg",
    )
    assert ok(photo, 201)["content_type"] == "image/jpeg"
    detail = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers()))
    assert detail["evidence_count"] == 2
    assert [e["kind"] for e in detail["evidence"]] == ["survey_report", "photo"]
    assert [e.kind for e in await timeline(ws, claim["id"])].count("evidence") == 2
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(select(DomainEvent.type).where(DomainEvent.type.like("claim.evid%")))
        ).scalars()
        assert list(events) == ["claim.evidence_added"] * 2
        audits = await s.execute(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.subject_id == uuid.UUID(claim["id"]),
                AuditLog.summary.like("Evidence %"),
            )
        )
        assert audits.scalar_one() == 2


# ---------------------------------------------------------------- AC2


async def test_ac2_an_existing_document_is_linked_without_copying_the_file(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    claim = await create(client, ws)
    upload = await client.post(
        DOCUMENTS,
        files={"file": ("bl-MSCU.pdf", pdf(), "application/pdf")},
        headers=ws.headers(),
    )
    existing = ok(upload, 201)
    before_docs, before_objects = await documents_in(ws), len(storage.objects)

    r = await attach(client, claim, ws.headers(), kind="bill_of_lading", document_id=existing["id"])
    made = ok(r, 201)
    assert made["document_id"] == existing["id"]
    assert made["file_name"] == "bl-MSCU.pdf"
    assert (await documents_in(ws), len(storage.objects)) == (before_docs, before_objects)

    # The same document twice on one claim is refused; another claim may use it too.
    again = await attach(client, claim, ws.headers(), kind="other", document_id=existing["id"])
    assert (again.status_code, code(again)) == (409, "evidence_duplicate")
    second = await create(client, ws, title="Second claim")
    assert (
        await attach(client, second, ws.headers(), kind="other", document_id=existing["id"])
    ).status_code == 201

    # Uploading the same bytes again reuses the stored file instead of making another.
    third = await create(client, ws, title="Third claim")
    same = ok(await attach(client, third, ws.headers(), data=pdf(), kind="bill_of_lading"), 201)
    assert same["document_id"] == existing["id"]
    assert await documents_in(ws) == before_docs


# ---------------------------------------------------------------- AC3


async def test_ac3_a_file_or_a_document_not_both_and_only_types_documents_take(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    existing = ok(
        await client.post(
            DOCUMENTS, files={"file": ("a.pdf", pdf(), "application/pdf")}, headers=ws.headers()
        ),
        201,
    )
    neither = await attach(client, claim, ws.headers())
    assert (neither.status_code, code(neither)) == (422, "evidence_file_or_document")
    both = await attach(client, claim, ws.headers(), data=pdf(), document_id=existing["id"])
    assert (both.status_code, code(both)) == (422, "evidence_file_or_document")

    # A Word file is refused by the documents service itself (415), nothing is stored.
    before = await documents_in(ws)
    docx = await attach(
        client,
        claim,
        ws.headers(),
        data=DOCX,
        filename="claim.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert docx.status_code == 415
    assert await documents_in(ws) == before
    assert await evidence_rows(ws, claim["id"]) == []

    # A kind outside the ten, an over-long note and an unknown document are refused.
    assert (await attach(client, claim, ws.headers(), data=pdf(), kind="selfie")).status_code == 422
    long_note = await attach(client, claim, ws.headers(), data=pdf(), note="x" * 501)
    assert long_note.status_code == 422
    missing = await attach(client, claim, ws.headers(), document_id=str(uuid.uuid4()))
    assert (missing.status_code, code(missing)) == (404, "document_not_found")
    empty = await attach(client, claim, ws.headers(), data=b"")
    assert empty.status_code == 400


# ---------------------------------------------------------------- AC4


async def test_ac4_the_survey_report_must_be_this_claims_evidence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    mine = await create(client, ws)
    theirs = await create(client, ws, title="Another claim")
    own = ok(await attach(client, mine, ws.headers(), data=pdf()), 201)
    foreign = ok(await attach(client, theirs, ws.headers(), data=pdf(), note="n"), 201)

    survey = {"surveyor": "SGS India", "report_evidence_id": foreign["id"]}
    r = await patch(client, ws, mine, {"survey": survey})
    assert (r.status_code, code(r)) == (422, "survey_report_unknown")
    r = await patch(
        client, ws, mine, {"survey": {**survey, "report_evidence_id": str(uuid.uuid4())}}
    )
    assert (r.status_code, code(r)) == (422, "survey_report_unknown")

    saved = ok(
        await patch(client, ws, mine, {"survey": {**survey, "report_evidence_id": own["id"]}})
    )
    assert saved["survey"]["report_evidence_id"] == own["id"]

    # Removing that file leaves the survey without a report rather than pointing at nothing.
    assert (
        await client.delete(f"{CLAIMS}/{mine['id']}/evidence/{own['id']}", headers=ws.headers())
    ).status_code == 204
    detail = ok(await client.get(f"{CLAIMS}/{mine['id']}", headers=ws.headers()))
    assert detail["survey"]["report_evidence_id"] is None


# ---------------------------------------------------------------- AC5


async def test_ac5_removing_evidence_unlinks_it_and_keeps_the_document(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    made = ok(await attach(client, claim, ws.headers(), data=pdf()), 201)
    docs = await documents_in(ws)

    gone = await client.delete(
        f"{CLAIMS}/{claim['id']}/evidence/{made['id']}", headers=ws.headers()
    )
    assert gone.status_code == 204
    assert await documents_in(ws) == docs
    assert (
        await client.get(f"{DOCUMENTS}/{made['document_id']}", headers=ws.headers())
    ).status_code == 200
    detail = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers()))
    assert (detail["evidence"], detail["evidence_count"]) == ([], 0)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        removed = await s.execute(
            select(func.count())
            .select_from(DomainEvent)
            .where(DomainEvent.type == "claim.evidence_removed")
        )
        assert removed.scalar_one() == 1

    # Gone is gone (404); the file can be attached again.
    again = await client.delete(
        f"{CLAIMS}/{claim['id']}/evidence/{made['id']}", headers=ws.headers()
    )
    assert again.status_code == 404
    assert (await attach(client, claim, ws.headers(), data=pdf())).status_code == 201


async def test_ac5_a_settled_claim_keeps_its_evidence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    made = ok(await attach(client, claim, ws.headers(), data=pdf()), 201)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Claim).where(Claim.id == uuid.UUID(claim["id"])).values(status="settled")
        )
    r = await client.delete(f"{CLAIMS}/{claim['id']}/evidence/{made['id']}", headers=ws.headers())
    assert (r.status_code, code(r)) == (409, "claim_closed")
    r = await attach(client, claim, ws.headers(), data=image(), kind="photo")
    assert (r.status_code, code(r)) == (409, "claim_closed")
    assert len(await evidence_rows(ws, claim["id"])) == 1


# ---------------------------------------------------------------- AC6


async def test_ac6_other_workspaces_see_nothing_and_writing_needs_trade_write(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    claim = await create(client, ws)
    made = ok(await attach(client, claim, ws.headers(), data=pdf()), 201)

    # Another workspace can neither add to, nor remove from, nor read this claim's evidence.
    other = other_ws.headers()
    assert (await attach(client, claim, other, data=pdf())).status_code == 404
    gone = await client.delete(f"{CLAIMS}/{claim['id']}/evidence/{made['id']}", headers=other)
    assert gone.status_code == 404
    assert (await client.get(f"{CLAIMS}/{claim['id']}", headers=other)).status_code == 404

    # Its own claim cannot link this workspace's document: 404, not "exists elsewhere".
    mine = await create(client, other_ws, headers=other_ws.headers())
    foreign = await attach(client, mine, other, kind="other", document_id=made["document_id"])
    assert (foreign.status_code, code(foreign)) == (404, "document_not_found")
    assert len(await evidence_rows(other_ws, mine["id"])) == 0

    # Evidence is reached only through its own claim.
    second = await create(client, ws, title="Another claim")
    wrong = await client.delete(
        f"{CLAIMS}/{second['id']}/evidence/{made['id']}", headers=ws.headers()
    )
    assert wrong.status_code == 404

    # Readers see the evidence; they can't add or remove it.
    viewer = await ws.add_member(Role.VIEWER)
    seen = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=viewer))
    assert seen["evidence_count"] == 1
    assert (await attach(client, claim, viewer, data=pdf())).status_code == 403
    assert (
        await client.delete(f"{CLAIMS}/{claim['id']}/evidence/{made['id']}", headers=viewer)
    ).status_code == 403
    assert (await attach(client, claim, {})).status_code in (401, 403)


# ---------------------------------------------------------------- review fixes


async def cost_hiding_member(client: httpx.AsyncClient, ws: Workspace) -> dict[str, str]:
    """Can edit claims, may not see costs (a custom role hiding the cost class)."""
    role = await create_role(
        client,
        ws,
        {
            "name": "Sales hiding cost",
            "permissions": [
                "tenant:read",
                "master:read",
                "trade:read",
                "trade:write",
                "documents:write",
            ],
            "hidden_fields": [{"field_class": "cost"}],
        },
    )
    return await member_with_role(client, ws, role)


async def test_supplier_cost_documents_are_hidden_from_readers_who_may_not_see_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    cost = ok(
        await client.post(
            DOCUMENTS,
            files={"file": ("supplier-po.pdf", pdf(), "application/pdf")},
            data={"document_type_code": "SUPPLIER_PO"},
            headers=ws.headers(),
        ),
        201,
    )
    linked = ok(
        await attach(client, claim, ws.headers(), kind="other", document_id=cost["id"]), 201
    )
    plain = ok(await attach(client, claim, ws.headers(), data=image(), kind="photo"), 201)

    who = await cost_hiding_member(client, ws)
    # Linking it is refused as if it did not exist; the claim shows neither it nor its count.
    other = await create(client, ws, title="Another claim")
    refused = await attach(client, other, who, kind="other", document_id=cost["id"])
    assert (refused.status_code, code(refused)) == (404, "document_not_found")
    seen = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=who))
    assert [e["id"] for e in seen["evidence"]] == [plain["id"]]
    assert seen["evidence_count"] == 1
    listed = ok(await client.get(CLAIMS, headers=who))
    assert {c["id"]: c["evidence_count"] for c in listed["items"]}[claim["id"]] == 1
    gone = await client.delete(f"{CLAIMS}/{claim['id']}/evidence/{linked['id']}", headers=who)
    assert gone.status_code == 404
    owner_view = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers()))
    assert owner_view["evidence_count"] == 2


async def test_only_the_current_version_of_a_document_can_be_linked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await buyer(client, ws)
    ship = await a_shipment(client, ws, party_id)
    claim = await create(client, ws)

    async def version(data: bytes) -> dict[str, Any]:
        r = await client.post(
            DOCUMENTS,
            files={"file": ("bl.pdf", data, "application/pdf")},
            data={"document_type_code": "BL_DRAFT", "shipment_id": ship["id"]},
            headers=ws.headers(),
        )
        return ok(r, 201)

    v1 = await version(pdf())
    v2 = await version(pdf([["BL", "second version"]]))
    old = await attach(client, claim, ws.headers(), kind="bill_of_lading", document_id=v1["id"])
    assert (old.status_code, code(old)) == (409, "document_not_current")
    assert (
        await attach(client, claim, ws.headers(), kind="bill_of_lading", document_id=v2["id"])
    ).status_code == 201


async def test_a_concurrent_duplicate_is_a_409_not_a_500(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = await create(client, ws)
    first = ok(await attach(client, claim, ws.headers(), data=pdf()), 201)

    async def not_seen(self: ClaimRepository, claim_id: uuid.UUID, document_id: uuid.UUID) -> None:
        return None  # the other request had not committed yet when this one looked

    monkeypatch.setattr(ClaimRepository, "evidence_for_document", not_seen)
    r = await attach(client, claim, ws.headers(), kind="other", document_id=first["document_id"])
    assert (r.status_code, code(r)) == (409, "evidence_duplicate")
    assert len(await evidence_rows(ws, claim["id"])) == 1


async def test_an_upload_shows_under_the_claims_shipment_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await buyer(client, ws)
    ship = await a_shipment(client, ws, party_id)
    claim = await create(client, ws, shipment_id=ship["id"])
    made = ok(await attach(client, claim, ws.headers(), data=image(), kind="photo"), 201)
    listed = ok(
        await client.get(DOCUMENTS, params={"shipment_id": ship["id"]}, headers=ws.headers())
    )
    assert made["document_id"] in {d["id"] for d in listed["items"]}


async def test_removing_the_survey_report_is_audited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim = await create(client, ws)
    own = ok(await attach(client, claim, ws.headers(), data=pdf()), 201)
    saved = ok(
        await patch(
            client, ws, claim, {"survey": {"surveyor": "SGS", "report_evidence_id": own["id"]}}
        )
    )
    before = saved["version"]
    await client.delete(f"{CLAIMS}/{claim['id']}/evidence/{own['id']}", headers=ws.headers())
    after = ok(await client.get(f"{CLAIMS}/{claim['id']}", headers=ws.headers()))
    assert after["version"] == before + 1
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (
            await s.execute(
                select(AuditLog.changes).where(
                    AuditLog.subject_id == uuid.UUID(claim["id"]),
                    AuditLog.summary == f"Claim {claim['ref']} changed",
                )
            )
        ).scalars()
        assert any("survey.report_evidence_id" in (c or {}) for c in rows)


async def test_an_oversized_evidence_file_is_413_and_nothing_is_stored(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim = await create(client, ws)
    monkeypatch.setattr(get_settings(), "document_max_bytes", 1000)
    before = await documents_in(ws)
    r = await attach(client, claim, ws.headers(), data=b"%PDF-1.4 " + b"0" * 5000)
    assert r.status_code == 413
    assert await documents_in(ws) == before
    assert await evidence_rows(ws, claim["id"]) == []
