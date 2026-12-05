"""Signing certificates, signing on finalise and signature reports over the API (#331, ADR 0362).

Certificates are generated at runtime (never committed). The signer is the real pyHanko adapter
(`SIGNING_PROVIDER=local`, the default). Generated documents use a renderer that returns a real
PDF, so the generated path can be signed too; received documents are synthetic PDFs.
"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text

from app.api.deps import get_pdf
from app.clients.pdf.base import RenderedFile
from app.clients.queue.fake import FakeTaskQueue
from app.clients.signing.factory import build_pdf_signer
from app.clients.signing.local import LocalPdfSigner
from app.clients.storage.fake import FakeStorage
from app.core.config import AppEnv, Settings
from app.core.constants import ActorType, Role
from app.core.exceptions import ConfigError
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.document import Document, DocumentField, DocumentPage, FieldEvidence
from app.models.signing_certificate import SigningCertificate
from app.services.document_service import RENDER_TASK, object_key
from tests.clients.signing.test_local_signer import (
    PASSWORD,
    key_der,
    make_pkcs12,
    swap_page_content,
    tamper,
)
from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace
from tests.synthetic_documents import pdf

API = "/api/v1"
DOCS = f"{API}/documents"


class PdfOrHtml:
    """The generated-document renderer: a real (synthetic) PDF, or HTML like the test fake."""

    def __init__(self) -> None:
        self.html_only = False

    async def render(self, html: str) -> RenderedFile:
        if self.html_only:
            return RenderedFile(html.encode(), "text/html", ".html")
        return RenderedFile(
            pdf((("SYNTHETIC GENERATED DOCUMENT", html[:40]),)), "application/pdf", ".pdf"
        )


@pytest.fixture
def renderer() -> PdfOrHtml:
    return PdfOrHtml()


@pytest.fixture
def app(app: FastAPI, renderer: PdfOrHtml) -> FastAPI:
    app.dependency_overrides[get_pdf] = lambda: renderer
    return app


def cert_url(signatory_id: str) -> str:
    return f"{API}/company/signatories/{signatory_id}/signing-certificate"


async def members(client: httpx.AsyncClient, ws: Workspace) -> list[dict[str, Any]]:
    r = await client.get(f"{API}/workspace/members", headers=ws.headers())
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return rows


async def signatories(
    client: httpx.AsyncClient, ws: Workspace, *, member_id: str | None = None
) -> tuple[str, str]:
    """Two signatories: one linked to `member_id`, one with no member."""
    r = await client.patch(
        f"{API}/workspace",
        json={
            "signatories": [
                {"name": "Asha Rao", "designation": "Director", "is_default": True,
                 "membership_id": member_id},
                {"name": "Ravi Iyer", "designation": "Manager"},
            ]
        },
        headers=ws.headers(),
    )  # fmt: skip
    assert r.status_code == 200, r.text
    first, second = r.json()["signatories"]
    return first["id"], second["id"]


async def upload_cert(
    client: httpx.AsyncClient,
    ws: Workspace,
    signatory_id: str,
    data: bytes,
    password: str = PASSWORD,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        cert_url(signatory_id),
        files={"file": ("signer.p12", data, "application/x-pkcs12")},
        data={"password": password},
        headers=headers or ws.headers(),
    )


async def received_pdf(client: httpx.AsyncClient, ws: Workspace, data: bytes | None = None) -> str:
    r = await client.post(
        DOCS,
        files={"file": ("invoice.pdf", data or pdf(), "application/pdf")},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    doc_id: str = r.json()["document"]["id"] if "document" in r.json() else r.json()["id"]
    return doc_id


async def finalize(
    client: httpx.AsyncClient,
    doc_id: str,
    headers: dict[str, str],
    signatory_id: str | None = None,
    **sign: str,
) -> httpx.Response:
    body = {"sign": {"signatory_id": signatory_id, **sign}} if signatory_id else None
    return await client.post(f"{DOCS}/{doc_id}/finalize", json=body, headers=headers)


async def rows(ws: Workspace, stmt: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return list((await s.execute(stmt)).scalars())


async def file_of(storage: FakeStorage, ws: Workspace, sha256: str) -> bytes:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    return await storage.get(ctx, object_key(sha256))


# ---------------------------------------------------------------- AC1


async def test_ac1_upload_encrypted_and_validation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    signatory, _ = await signatories(client, ws)
    data, key, cert = make_pkcs12()
    r = await upload_cert(client, ws, signatory, data)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["signatory_id"] == signatory
    assert body["subject"] == "O=Synthetic Exports,CN=Synthetic Signer"
    assert body["expired"] is False
    assert body["serial"] == format(cert.serial_number, "X")
    assert len(body["fingerprint_sha256"]) == 64
    assert set(body) == {
        "signatory_id", "subject", "issuer", "serial", "not_before", "not_after",
        "fingerprint_sha256", "expired", "uploaded_at",
    }  # fmt: skip
    # Stored encrypted: no key, certificate, archive or password bytes in the column.
    [row] = await rows(ws, select(SigningCertificate))
    stored = row.encrypted_pkcs12
    assert stored.startswith(b"enc:v1:")
    from cryptography.hazmat.primitives import serialization

    for secret in (
        key_der(key),
        cert.public_bytes(serialization.Encoding.DER),
        data,
        PASSWORD.encode(),
    ):
        assert secret not in stored
    assert (await client.get(cert_url(signatory), headers=ws.headers())).json() == body

    # Refusals: wrong password, no key, no signing usage -> 422; expired -> 409.
    wrong = await upload_cert(client, ws, signatory, data, password="not-the-password")
    assert wrong.status_code == 422
    assert wrong.json()["details"]["code"] == "certificate_invalid"
    no_key = await upload_cert(client, ws, signatory, make_pkcs12(with_key=False)[0])
    assert no_key.status_code == 422
    assert no_key.json()["details"]["code"] == "certificate_invalid"
    no_usage = await upload_cert(client, ws, signatory, make_pkcs12(can_sign=False)[0])
    assert no_usage.status_code == 422
    assert no_usage.json()["details"]["code"] == "certificate_invalid"
    expired = await upload_cert(
        client, ws, signatory, make_pkcs12(not_before_days=-30, days_valid=10)[0]
    )
    assert expired.status_code == 409
    assert expired.json()["details"]["code"] == "certificate_expired"
    # Nothing was replaced by the refusals.
    assert len(await rows(ws, select(SigningCertificate))) == 1

    # settings:manage to upload or remove; tenant:read to read.
    viewer = await ws.add_member(Role.VIEWER)
    sales = await ws.add_member(Role.SALES)
    assert (await upload_cert(client, ws, signatory, data, headers=sales)).status_code == 403
    assert (await client.delete(cert_url(signatory), headers=sales)).status_code == 403
    assert (await client.get(cert_url(signatory), headers=viewer)).status_code == 200

    # Replacing archives the old row; removing archives the current one.
    second = await upload_cert(client, ws, signatory, make_pkcs12(name="Second Signer")[0])
    assert second.status_code == 201
    assert second.json()["fingerprint_sha256"] != body["fingerprint_sha256"]
    assert (await client.delete(cert_url(signatory), headers=ws.headers())).status_code == 204
    gone = await client.get(cert_url(signatory), headers=ws.headers())
    assert gone.status_code == 404
    assert gone.json()["details"]["code"] == "no_certificate"
    kept = await rows(ws, select(SigningCertificate))
    assert len(kept) == 2
    assert all(r.archived_at is not None for r in kept)
    unknown = await client.get(cert_url(str(uuid.uuid4())), headers=ws.headers())
    assert unknown.status_code == 404


# ---------------------------------------------------------------- AC2


async def test_ac2_sign_on_finalise_valid(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    finance = await ws.add_member(Role.FINANCE, name="Asha Finance")
    member = next(m for m in await members(client, ws) if m["role"] == "finance")
    signatory, _ = await signatories(client, ws, member_id=member["membership_id"])
    up = await upload_cert(client, ws, signatory, make_pkcs12()[0])
    fingerprint = up.json()["fingerprint_sha256"]
    original = pdf()
    doc_id = await received_pdf(client, ws, original)

    r = await finalize(
        client, doc_id, finance, signatory,
        reason="Commercial invoice", location="Synthetic City",
    )  # fmt: skip
    assert r.status_code == 200, r.text
    signed = r.json()["document"]
    assert signed["signed"] is True
    assert signed["version"] == 2
    assert signed["locked_at"] is not None
    assert signed["status"] == "approved"
    assert signed["id"] != doc_id

    # pyHanko validates the stored file: intact, whole document, this certificate.
    data = await file_of(storage, ws, signed["sha256"])
    assert data.startswith(original)
    [sig] = await LocalPdfSigner().verify_pdf(data)
    assert sig.intact
    assert sig.valid
    assert sig.covers_whole_document
    assert sig.certificate_fingerprint_sha256 == fingerprint
    assert sig.signer_name == "Asha Rao"

    # Same lineage: the finalised unsigned version is kept, locked, not current.
    old = (await client.get(f"{DOCS}/{doc_id}", headers=ws.headers())).json()
    assert old["is_current"] is False
    assert old["signed"] is False
    assert old["locked_at"] is not None
    assert old["lineage_id"] == signed["lineage_id"]
    versions = (await client.get(f"{DOCS}/{signed['id']}/versions", headers=ws.headers())).json()
    assert [v["version"] for v in versions] == [2, 1]

    [audit] = await rows(ws, select(AuditLog).where(AuditLog.action == "document.signed"))
    assert audit.subject_id == uuid.UUID(signed["id"])
    assert audit.changes["certificate_fingerprint_sha256"] == fingerprint
    assert audit.changes["signatory_id"] == signatory
    [event] = await rows(ws, select(DomainEvent).where(DomainEvent.type == "document.signed"))
    assert event.payload["certificate_fingerprint_sha256"] == fingerprint

    # Finalising the signed version again signs nothing more.
    again = await finalize(client, signed["id"], ws.headers(), signatory)
    assert again.status_code == 200
    assert again.json()["document"]["id"] == signed["id"]
    assert len(await rows(ws, select(AuditLog).where(AuditLog.action == "document.signed"))) == 1


async def test_ac2_generated_document_signed_and_revised(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    signatory, _ = await signatories(client, ws)
    await upload_cert(client, ws, signatory, make_pkcs12()[0])
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    r = await finalize(client, gen["document_id"], ws.headers(), signatory)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["signed"] is True
    assert body["generated_document"]["status"] == "issued"
    # The generated record follows the signed file, so revising starts from it.
    assert body["generated_document"]["document_id"] == body["document"]["id"]
    [sig] = await LocalPdfSigner().verify_pdf(
        await file_of(storage, ws, body["document"]["sha256"])
    )
    assert sig.valid
    rev = await client.post(
        f"{DOCS}/{body['document']['id']}/revise", json={"reason": "Corrected"},
        headers=ws.headers(),
    )  # fmt: skip
    assert rev.status_code == 201, rev.text
    assert rev.json()["document"]["version"] == 3
    assert rev.json()["document"]["signed"] is False


async def test_ac2_signed_received_document_keeps_pages_and_fields(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    """Signing a rendered, read received document: the signed version takes over its pages,
    fields and evidence, and is neither rendered nor read again (ADR 0362)."""
    signatory, _ = await signatories(client, ws)
    await upload_cert(client, ws, signatory, make_pkcs12()[0])
    doc_id = await received_pdf(client, ws)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        doc = await s.get(Document, uuid.UUID(doc_id))
        assert doc is not None
        doc.render_status, doc.page_count, doc.has_text_layer = "ready", 1, True
        words = [{"t": "INV-1", "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.12, "l": 0}]
        page = DocumentPage(
            tenant_id=ws.tenant_id, document_id=doc.id, page_number=1, image_key="pages/1.png",
            width_px=100, height_px=140, has_text_layer=True, words=words,
        )  # fmt: skip
        field = DocumentField(
            tenant_id=ws.tenant_id, document_id=doc.id, field_key="invoice.number",
            value_text="INV-1", status="needs_review",
        )  # fmt: skip
        s.add_all([page, field])
        await s.flush()
        proof = FieldEvidence(
            tenant_id=ws.tenant_id, document_field_id=field.id, page_number=1, quote="INV-1",
            source="text", boxes=[],
        )  # fmt: skip
        s.add(proof)
    queue.enqueued.clear()

    r = await finalize(client, doc_id, ws.headers(), signatory)
    assert r.status_code == 200, r.text
    signed = r.json()["document"]
    assert signed["signed"] is True
    assert signed["render_status"] == "ready"
    assert signed["page_count"] == 1
    # Nothing is rendered again, so no second AI reading is queued for the signed version.
    assert [t for t in queue.enqueued if t.task == RENDER_TASK] == []

    new_id = uuid.UUID(signed["id"])
    [new_page] = await rows(ws, select(DocumentPage).where(DocumentPage.document_id == new_id))
    assert (new_page.image_key, new_page.words) == ("pages/1.png", words)
    [new_field] = await rows(ws, select(DocumentField).where(DocumentField.document_id == new_id))
    assert (new_field.field_key, new_field.value_text) == ("invoice.number", "INV-1")
    [copied] = await rows(
        ws, select(FieldEvidence).where(FieldEvidence.document_field_id == new_field.id)
    )
    assert copied.quote == "INV-1"
    # The finalised version keeps its own rows.
    old = await rows(
        ws, select(DocumentField).where(DocumentField.document_id == uuid.UUID(doc_id))
    )
    assert len(old) == 1
    fields = await client.get(f"{DOCS}/{signed['id']}/fields", headers=ws.headers())
    assert fields.status_code == 200, fields.text
    assert "INV-1" in fields.text


# ---------------------------------------------------------------- AC3


async def test_ac3_who_may_sign(
    client: httpx.AsyncClient, ws: Workspace, renderer: PdfOrHtml
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    member = next(m for m in await members(client, ws) if m["role"] == "finance")
    signatory, unlinked = await signatories(client, ws, member_id=member["membership_id"])
    await upload_cert(client, ws, signatory, make_pkcs12()[0])

    # Another member who may finalise, but isn't the signatory's member: 403, nothing locked.
    operations = await ws.add_member(Role.OPERATIONS)
    doc_id = await received_pdf(client, ws)
    r = await finalize(client, doc_id, operations, signatory)
    assert r.status_code == 403
    assert r.json()["details"]["code"] == "not_signatory"
    doc = (await client.get(f"{DOCS}/{doc_id}", headers=ws.headers())).json()
    assert doc["locked_at"] is None
    assert doc["signed"] is False
    # An admin is not an owner either.
    admin = await ws.add_member(Role.ADMIN)
    assert (await finalize(client, doc_id, admin, signatory)).status_code == 403
    # Without documents:finalize nobody signs.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await finalize(client, doc_id, viewer, signatory)).status_code == 403

    # A signatory without a certificate: 404 no_certificate (an owner asking).
    none = await finalize(client, doc_id, ws.headers(), unlinked)
    assert none.status_code == 404
    assert none.json()["details"]["code"] == "no_certificate"

    # A draft that isn't a finalised PDF (an HTML draft render) is never signed: 409, not locked.
    renderer.html_only = True
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    draft = await finalize(client, gen["document_id"], ws.headers(), signatory)
    assert draft.status_code == 409
    assert draft.json()["details"]["code"] == "sign_requires_final"
    still = (await client.get(f"{DOCS}/{gen['document_id']}", headers=ws.headers())).json()
    assert still["locked_at"] is None

    # The signatory's own member and an owner may sign.
    ok = await finalize(client, doc_id, finance, signatory)
    assert ok.status_code == 200, ok.text
    assert ok.json()["document"]["signed"] is True
    other = await received_pdf(client, ws, pdf((("ANOTHER SYNTHETIC INVOICE",),)))
    by_owner = await finalize(client, other, ws.headers(), signatory)
    assert by_owner.status_code == 200, by_owner.text

    # An expired certificate can't sign: 409 certificate_expired.
    async def expire() -> None:
        ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, ws.sessions) as s:
            await s.execute(
                text(
                    "UPDATE signing_certificates SET not_before = now() - interval '30 days',"
                    " not_after = now() - interval '1 day' WHERE archived_at IS NULL"
                )
            )

    await expire()
    third = await received_pdf(client, ws, pdf((("THIRD SYNTHETIC INVOICE",),)))
    late = await finalize(client, third, ws.headers(), signatory)
    assert late.status_code == 409
    assert late.json()["details"]["code"] == "certificate_expired"
    assert (await client.get(cert_url(signatory), headers=ws.headers())).json()["expired"] is True


# ---------------------------------------------------------------- AC4


async def test_ac4_verify_and_tamper(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    signatory, _ = await signatories(client, ws)
    fingerprint = (await upload_cert(client, ws, signatory, make_pkcs12()[0])).json()[
        "fingerprint_sha256"
    ]
    doc_id = await received_pdf(client, ws)
    signed = (await finalize(client, doc_id, ws.headers(), signatory)).json()["document"]

    r = await client.get(f"{DOCS}/{signed['id']}/signatures", headers=ws.headers())
    assert r.status_code == 200, r.text
    [sig] = r.json()
    assert sig["valid"] is True
    assert sig["intact"] is True
    assert sig["covers_whole_document"] is True
    assert sig["signer_name"] == "Asha Rao"
    assert sig["certificate_fingerprint_sha256"] == fingerprint
    assert sig["certificate_subject"] == "O=Synthetic Exports,CN=Synthetic Signer"
    assert sig["revocation_checked"] is False
    assert sig["signed_at"] is not None
    assert "revocation_not_checked" in sig["problems"]
    # The unsigned finalised version has none.
    unsigned = await client.get(f"{DOCS}/{doc_id}/signatures", headers=ws.headers())
    assert unsigned.json() == []

    # A tampered copy of the signed file reports intact: false.
    data = await file_of(storage, ws, signed["sha256"])
    tampered = await received_pdf(client, ws, tamper(data))
    [bad] = (await client.get(f"{DOCS}/{tampered}/signatures", headers=ws.headers())).json()
    assert bad["intact"] is False
    assert bad["valid"] is False
    assert "modified_after_signing" in bad["problems"]
    # Content swapped in an update appended after the signature: the signed bytes are intact,
    # but the signature no longer vouches for what the file shows.
    forged = await received_pdf(client, ws, swap_page_content(data))
    [swapped] = (await client.get(f"{DOCS}/{forged}/signatures", headers=ws.headers())).json()
    assert swapped["intact"] is True
    assert swapped["valid"] is False
    assert "illegal_modifications" in swapped["problems"]
    # trade:read is enough to read signatures.
    viewer = await ws.add_member(Role.VIEWER)
    assert (
        await client.get(f"{DOCS}/{signed['id']}/signatures", headers=viewer)
    ).status_code == 200


# ---------------------------------------------------------------- AC5


async def test_ac5_no_secrets_in_logs(
    client: httpx.AsyncClient,
    ws: Workspace,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    signatory, _ = await signatories(client, ws)
    data, key, _ = make_pkcs12()
    responses = [
        await upload_cert(client, ws, signatory, data, password="Wrong-Synthetic-Secret-77"),
        await upload_cert(client, ws, signatory, data),
    ]
    doc_id = await received_pdf(client, ws)
    responses.append(await finalize(client, doc_id, ws.headers(), signatory))
    responses.append(await client.get(cert_url(signatory), headers=ws.headers()))
    assert [r.status_code for r in responses] == [422, 201, 200, 200]

    der = key_der(key)
    secrets = [
        PASSWORD,
        "Wrong-Synthetic-Secret-77",
        base64.b64encode(der).decode(),
        base64.b64encode(data).decode(),
        der.hex(),
        data.hex(),
    ]
    out, err = capfd.readouterr()
    logged = caplog.text + "".join(str(r.__dict__) for r in caplog.records) + out + err
    bodies = "".join(r.text for r in responses)
    audit = await rows(ws, select(AuditLog))
    events = await rows(ws, select(DomainEvent))
    stored = json.dumps(
        [[a.summary, a.changes] for a in audit] + [e.payload for e in events], default=str
    )
    assert audit, "audit rows were written"
    for secret in secrets:
        for where, haystack in (("logs", logged), ("responses", bodies), ("audit", stored)):
            assert secret not in haystack, f"secret found in {where}"
            assert secret[:48] not in haystack, f"secret prefix found in {where}"


# ---------------------------------------------------------------- AC6


async def test_ac6_fake_refused_and_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    for env in (AppEnv.STAGING, AppEnv.PRODUCTION):
        with pytest.raises(ConfigError):
            build_pdf_signer(
                Settings(_env_file=None, app_env=env, signing_provider="fake")  # type: ignore[call-arg]
            )

    signatory, _ = await signatories(client, ws)
    await upload_cert(client, ws, signatory, make_pkcs12()[0])
    doc_id = await received_pdf(client, ws)
    signed = (await finalize(client, doc_id, ws.headers(), signatory)).json()["document"]

    # The other workspace can't read, replace, remove or sign with it.
    assert (await client.get(cert_url(signatory), headers=other_ws.headers())).status_code == 404
    assert (await client.delete(cert_url(signatory), headers=other_ws.headers())).status_code == 404
    theirs = await upload_cert(client, other_ws, signatory, make_pkcs12()[0])
    assert theirs.status_code == 404
    their_doc = await received_pdf(client, other_ws)
    r = await finalize(client, their_doc, other_ws.headers(), signatory)
    assert r.status_code == 404
    assert r.json()["details"]["code"] == "signatory_not_found"
    assert (
        await client.get(f"{DOCS}/{signed['id']}/signatures", headers=other_ws.headers())
    ).status_code == 404
    # RLS: the other tenant's transaction sees none of the rows.
    assert await rows(other_ws, select(SigningCertificate)) == []
    assert len(await rows(ws, select(SigningCertificate))) == 1
