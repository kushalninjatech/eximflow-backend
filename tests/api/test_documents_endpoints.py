"""Document endpoints with stubbed services: auth, permissions, multipart parsing, status codes,
redirects and If-Match handling. The real flow runs in tests/integration/documents."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_document_field_service,
    get_document_record_service,
    get_document_service,
)
from app.core.constants import Role
from app.core.document_constants import FieldDataType, FieldGroup, FieldStatus
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.document import (
    DocumentRead,
    DocumentUploadMeta,
    DocumentUploadResult,
    FieldCorrectionIn,
    FieldRead,
    SignedUrlRead,
    UploadedFile,
)
from tests.synthetic_documents import pdf

NOW = datetime(2026, 12, 1, tzinfo=UTC)
DOC_ID = uuid.uuid4()


def document(**overrides: Any) -> DocumentRead:
    values: dict[str, Any] = {
        "id": DOC_ID,
        "lineage_id": DOC_ID,
        "version": 1,
        "is_current": True,
        "supersedes_id": None,
        "document_type_code": "BL_DRAFT",
        "source": "received",
        "status": "in_review",
        "shipment_id": None,
        "sales_order_id": None,
        "purchase_order_id": None,
        "doc_number": None,
        "issued_on": None,
        "received_at": NOW,
        "received_via_message_id": None,
        "sha256": "0" * 64,
        "mime_type": "application/pdf",
        "size_bytes": 10,
        "original_filename": "bl.pdf",
        "page_count": None,
        "has_text_layer": None,
        "render_status": "pending",
        "render_error": None,
        "rendered_at": None,
        "created_at": NOW,
        "updated_at": NOW,
        "created_by": None,
    }
    values.update(overrides)
    return DocumentRead.model_validate(values)


def field(version: int = 2) -> FieldRead:
    return FieldRead(
        id=uuid.uuid4(),
        key="consignee.text",
        label="Consignee",
        data_type=FieldDataType.TEXT,
        field_group=FieldGroup.PARTIES,
        row_index=None,
        value="X",
        normalized="X",
        status=FieldStatus.CORRECTED,
        confidence=0.9,
        is_high_stakes=True,
        model=None,
        prompt_version=None,
        ai_run_id=None,
        version=version,
        reviewed_by=None,
        reviewed_at=None,
        evidence=[],
    )


class StubDocuments:
    def __init__(self) -> None:
        self.created = True
        self.uploads: list[tuple[DocumentUploadMeta, UploadedFile]] = []
        self.subjects: list[tuple[object, object]] = []

    async def upload(
        self,
        meta: DocumentUploadMeta,
        file: UploadedFile,
        *,
        subject_type: object = None,
        subject_id: object = None,
    ) -> DocumentUploadResult:
        self.uploads.append((meta, file))
        self.subjects.append((subject_type, subject_id))
        return DocumentUploadResult(document=document(), created=self.created)

    async def page_image_url(self, document_id: uuid.UUID, page: int) -> SignedUrlRead:
        return SignedUrlRead(url=f"https://s3.example.test/p{page}.png?sig=x", expires_at=NOW)

    async def download_url(self, document_id: uuid.UUID) -> SignedUrlRead:
        return SignedUrlRead(
            url="https://s3.example.test/f?sig=x", expires_at=NOW + timedelta(minutes=5)
        )


class StubFields:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def correct(
        self,
        document_id: uuid.UUID,
        key: str,
        row: int | None,
        body: FieldCorrectionIn,
        *,
        expected_version: int | None,
    ) -> FieldRead:
        self.calls.append(("correct", (key, row, expected_version)))
        return field()

    async def confirm(
        self, document_id: uuid.UUID, key: str, row: int | None, *, expected_version: int
    ) -> FieldRead:
        self.calls.append(("confirm", (key, row, expected_version)))
        return field(3)


@pytest.fixture
def role() -> Role:
    return Role.OPS


@pytest.fixture
def stubs(app: FastAPI, role: Role) -> tuple[StubDocuments, StubFields]:
    docs, fields = StubDocuments(), StubFields()
    user = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="ops@example.test",
        permissions=permissions_for(role),
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_document_service] = lambda: docs
    # Uploads go through the record service (any subject, ADR 0094); the stub stands for both.
    app.dependency_overrides[get_document_record_service] = lambda: docs
    app.dependency_overrides[get_document_field_service] = lambda: fields
    return docs, fields


URL = "/api/v1/documents"


async def test_upload_needs_a_token(client: httpx.AsyncClient) -> None:
    r = await client.post(URL, files={"file": ("bl.pdf", pdf(), "application/pdf")})
    assert r.status_code == 401


async def test_upload_returns_201_with_the_parsed_form(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    shipment = uuid.uuid4()
    r = await client.post(
        URL,
        files={"file": ("bl.pdf", pdf(), "application/pdf")},
        data={
            "document_type_code": "bl_draft",
            "shipment_id": str(shipment),
            "source": "manual",
            "issued_on": "2026-11-30",
        },
    )
    assert r.status_code == 201, r.text
    meta, file = stubs[0].uploads[0]
    assert meta.document_type_code == "BL_DRAFT"
    assert meta.shipment_id == shipment
    assert meta.source == "manual"
    assert file.filename == "bl.pdf"
    assert file.data.startswith(b"%PDF-")


async def test_upload_passes_any_subject_through(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    party = uuid.uuid4()
    r = await client.post(
        URL,
        files={"file": ("kyc.pdf", pdf(), "application/pdf")},
        data={"subject_type": "party", "subject_id": str(party)},
    )
    assert r.status_code == 201, r.text
    assert stubs[0].subjects == [("party", party)]


async def test_upload_refuses_an_unknown_subject_type(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.post(
        URL,
        files={"file": ("kyc.pdf", pdf(), "application/pdf")},
        data={"subject_type": "spaceship", "subject_id": str(uuid.uuid4())},
    )
    assert r.status_code == 422
    assert stubs[0].uploads == []


async def test_upload_of_a_known_file_is_200(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    stubs[0].created = False
    r = await client.post(URL, files={"file": ("bl.pdf", pdf(), "application/pdf")})
    assert r.status_code == 200


@pytest.mark.parametrize(
    "data",
    [
        {"source": "generated"},
        {"shipment_id": "not-a-uuid"},
        {"document_type_code": "has spaces"},
        {"issued_on": "30/11/2026"},
    ],
)
async def test_upload_form_validation_is_422(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields], data: dict[str, str]
) -> None:
    r = await client.post(URL, files={"file": ("bl.pdf", pdf(), "application/pdf")}, data=data)
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"


async def test_upload_without_a_file_is_422(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.post(URL, data={"document_type_code": "CI"})
    assert r.status_code == 422


@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_upload_needs_documents_write(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.post(URL, files={"file": ("bl.pdf", pdf(), "application/pdf")})
    assert r.status_code == 403
    assert stubs[0].uploads == []


async def test_page_image_redirects_to_a_signed_url(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.get(f"{URL}/{DOC_ID}/pages/2.png")
    assert r.status_code == 307
    assert r.headers["location"] == "https://s3.example.test/p2.png?sig=x"
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("page", ["0", "abc", "-1"])
async def test_page_number_is_validated(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields], page: str
) -> None:
    r = await client.get(f"{URL}/{DOC_ID}/pages/{page}.png")
    assert r.status_code in (404, 422)


@pytest.mark.parametrize("role", [Role.VIEWER])
async def test_viewer_may_read_but_not_review(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    assert (await client.get(f"{URL}/{DOC_ID}/download")).status_code == 200
    r = await client.post(
        f"{URL}/{DOC_ID}/fields/consignee.text/confirm", headers={"If-Match": 'W/"1"'}
    )
    assert r.status_code == 403


async def test_download_is_not_cached(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.get(f"{URL}/{DOC_ID}/download")
    assert r.json()["url"].startswith("https://s3.example.test/")
    assert r.headers["cache-control"] == "no-store"


async def test_correct_passes_if_match_and_row_and_sets_etag(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.patch(
        f"{URL}/{DOC_ID}/fields/line.quantity?row_index=2",
        json={"value": "1200 bags", "reason": "typo"},
        headers={"If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"2"'
    assert stubs[1].calls == [("correct", ("line.quantity", 2, 1))]


async def test_correct_without_if_match_lets_the_service_decide(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.patch(
        f"{URL}/{DOC_ID}/fields/notify.text", json={"value": "Same as consignee"}
    )
    assert r.status_code == 200
    assert stubs[1].calls == [("correct", ("notify.text", None, None))]


async def test_garbled_if_match_is_412(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.patch(
        f"{URL}/{DOC_ID}/fields/notify.text", json={"value": "x"}, headers={"If-Match": "nope"}
    )
    assert r.status_code == 412


async def test_confirm_requires_if_match(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.post(f"{URL}/{DOC_ID}/fields/notify.text/confirm")
    assert r.status_code == 428
    r = await client.post(
        f"{URL}/{DOC_ID}/fields/notify.text/confirm", headers={"If-Match": 'W/"2"'}
    )
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"3"'


@pytest.mark.parametrize("key", ["Consignee", "a..b", "x" * 81])
async def test_field_key_is_validated(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields], key: str
) -> None:
    r = await client.patch(f"{URL}/{DOC_ID}/fields/{key}", json={"value": "x"})
    assert r.status_code == 422


async def test_correction_body_is_strict(
    client: httpx.AsyncClient, stubs: tuple[StubDocuments, StubFields]
) -> None:
    r = await client.patch(
        f"{URL}/{DOC_ID}/fields/notify.text", json={"value": "x", "status": "confirmed"}
    )
    assert r.status_code == 422
