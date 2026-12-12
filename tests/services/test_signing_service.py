"""SigningService without a database (ADR 0362): certificate upload checks and sealing, who may
sign, never signing drafts, the signed version, verification. Repositories are in-memory
stand-ins; the signer is the real pyHanko adapter with runtime-generated certificates."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.clients.signing.local import LocalPdfSigner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.files import sha256_hex
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.db.field_encryption import FieldDecryptionError
from app.models.document import Document
from app.models.signing_certificate import SigningCertificate
from app.repositories.signing_certificate import open_pkcs12 as unseal
from app.repositories.signing_certificate import seal_pkcs12
from app.schemas.auth import CurrentUser
from app.schemas.signing import SignRequest
from app.services.document_service import RENDER_TASK, object_key
from app.services.signing_service import SigningRepositories, SigningService
from tests.clients.signing.test_local_signer import (
    PASSWORD,
    key_der,
    make_pkcs12,
    swap_page_content,
    tamper,
)
from tests.synthetic_documents import pdf

# ---------------------------------------------------------------- in-memory stand-ins


@dataclass
class Certificates:
    rows: list[SigningCertificate] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)

    async def lock_key(self, key: str) -> None:
        self.calls.append(f"lock {key}")

    async def active_for(self, signatory_id: uuid.UUID, *, lock: bool = False) -> Any:
        self.calls.append("active_for")
        return next(
            (r for r in self.rows if r.signatory_id == signatory_id and r.archived_at is None),
            None,
        )

    async def add_sealed(self, row: SigningCertificate, archive: bytes) -> SigningCertificate:
        row.encrypted_pkcs12 = seal_pkcs12(row.tenant_id, archive)
        row.created_at = clock.now()
        self.rows.append(row)
        return row

    async def flush(self) -> None: ...

    async def refresh(self, row: Any) -> None: ...

    def open_material(self, row: SigningCertificate) -> bytes:
        return unseal(row.tenant_id, row.encrypted_pkcs12)


@dataclass
class Documents:
    rows: dict[uuid.UUID, Document] = field(default_factory=dict)

    async def get_doc(self, document_id: uuid.UUID, *, lock: bool = False) -> Document | None:
        return self.rows.get(document_id)

    async def lock_key(self, key: str) -> None: ...

    async def sha_exists(self, sha: str) -> bool:
        return any(d.sha256 == sha for d in self.rows.values())

    async def flush(self) -> None: ...

    async def add(self, doc: Document) -> Document:
        now = clock.now()
        doc.created_at = doc.updated_at = now
        doc.row_version = 1
        self.rows[doc.id] = doc
        return doc

    async def refresh(self, doc: Document) -> None: ...


@dataclass
class SignedVersions:
    """Rendered pages and fields per document id (stand-ins for the copied rows)."""

    pages: dict[uuid.UUID, list[str]] = field(default_factory=dict)
    fields: dict[uuid.UUID, list[str]] = field(default_factory=dict)

    async def carry_over(self, source: Document, target: Document) -> int:
        pages = self.pages.get(source.id, [])
        if not pages:
            return 0
        self.pages[target.id] = list(pages)
        self.fields[target.id] = list(self.fields.get(source.id, []))
        return len(pages)


@dataclass
class Tenants:
    tenant: Any

    async def get(self, _: uuid.UUID) -> Any:
        return self.tenant


@dataclass
class Log:
    rows: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.rows.append(kw)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.rows.append(kw)


@dataclass
class World:
    service: SigningService
    certificates: Certificates
    documents: Documents
    signed_versions: SignedVersions
    audit: Log
    events: Log
    storage: FakeStorage
    queue: FakeTaskQueue
    ctx: TenantContext
    signatory_id: uuid.UUID
    member_id: uuid.UUID


def user(ctx: TenantContext, role: Role, membership_id: uuid.UUID | None = None) -> CurrentUser:
    return CurrentUser(
        user_id=ctx.actor_id or uuid.uuid4(),
        tenant_id=ctx.tenant_id,
        membership_id=membership_id or uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


@pytest.fixture
def world() -> World:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    signatory_id, member_id = uuid.uuid4(), uuid.uuid4()
    tenant = type("T", (), {})()
    tenant.signatories = [
        {
            "id": str(signatory_id),
            "name": "Asha Rao",
            "designation": "Director",
            "membership_id": str(member_id),
            "is_default": True,
        },
        {"id": str(uuid.uuid4()), "name": "No Member", "designation": "Manager"},
    ]
    certificates, documents, audit, events = Certificates(), Documents(), Log(), Log()
    signed_versions = SignedVersions()
    storage, queue = FakeStorage(), FakeTaskQueue()
    repos = SigningRepositories(
        certificates=certificates,  # type: ignore[arg-type]
        documents=documents,  # type: ignore[arg-type]
        tenants=Tenants(tenant),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        costs=None,  # type: ignore[arg-type]
        signed_versions=signed_versions,  # type: ignore[arg-type]
    )
    service = SigningService(
        ctx, repos, storage=storage, queue=queue, signer=LocalPdfSigner, costs_visible=True
    )
    return World(
        service, certificates, documents, signed_versions, audit, events, storage, queue, ctx,
        signatory_id, member_id,
    )  # fmt: skip


async def stored_doc(
    w: World, data: bytes, *, locked: bool, mime: str = "application/pdf"
) -> Document:
    sha = sha256_hex(data)
    await w.storage.put(w.ctx, object_key(sha), data, mime)
    now = clock.now()
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=w.ctx.tenant_id,
        lineage_id=uuid.uuid4(),
        version=1,
        is_current=True,
        supersedes_id=None,
        document_type_code="INVOICE",
        source="received",
        status="approved" if locked else "draft",
        storage_key=object_key(sha),
        sha256=sha,
        mime_type=mime,
        size_bytes=len(data),
        original_filename="invoice.pdf",
        render_status="ready",
        locked_at=now if locked else None,
        locked_by=w.ctx.actor_id if locked else None,
        signed=False,
    )
    return await w.documents.add(doc)


async def upload(w: World, **kw: Any) -> Any:
    data, _, _ = make_pkcs12(**kw)
    owner = user(w.ctx, Role.OWNER)
    return await w.service.upload(w.signatory_id, data, PASSWORD, owner)


# ---------------------------------------------------------------- certificates


async def test_upload_seals_the_archive_and_returns_metadata(world: World) -> None:
    data, key, _cert = make_pkcs12()
    read = await world.service.upload(
        world.signatory_id, data, PASSWORD, user(world.ctx, Role.OWNER)
    )
    assert read.subject == "O=Synthetic Exports,CN=Synthetic Signer"
    assert read.expired is False
    [row] = world.certificates.rows
    assert row.encrypted_pkcs12.startswith(b"enc:v1:")
    assert key_der(key) not in row.encrypted_pkcs12
    assert data not in row.encrypted_pkcs12
    assert PASSWORD.encode() not in row.encrypted_pkcs12
    [audit] = world.audit.rows
    assert audit["action"] == "signing_certificate.uploaded"
    assert audit["changes"]["fingerprint_sha256"] == read.fingerprint_sha256
    # The sealed archive is bound to its tenant: another tenant's key context can't open it.
    with pytest.raises(FieldDecryptionError):
        unseal(uuid.uuid4(), row.encrypted_pkcs12)


async def test_upload_replaces_and_archives_the_previous(world: World) -> None:
    first = await upload(world)
    second = await upload(world, name="Second Signer")
    assert first.fingerprint_sha256 != second.fingerprint_sha256
    archived, active = world.certificates.rows
    assert archived.archived_at is not None
    assert active.archived_at is None
    assert (await world.service.get(world.signatory_id)).fingerprint_sha256 == (
        second.fingerprint_sha256
    )


@pytest.mark.parametrize(
    ("kw", "password", "error", "code"),
    [
        ({}, "wrong-password", UnprocessableError, "certificate_invalid"),
        ({"with_key": False}, PASSWORD, UnprocessableError, "certificate_invalid"),
        ({"can_sign": False}, PASSWORD, UnprocessableError, "certificate_invalid"),
        ({"not_before_days": 5}, PASSWORD, UnprocessableError, "certificate_invalid"),
        (
            {"not_before_days": -30, "days_valid": 10},
            PASSWORD,
            ConflictError,
            "certificate_expired",
        ),
    ],
)
async def test_upload_refuses(
    world: World, kw: dict[str, Any], password: str, error: type[Exception], code: str
) -> None:
    data, _, _ = make_pkcs12(**kw)
    with pytest.raises(error) as exc:
        await world.service.upload(world.signatory_id, data, password, user(world.ctx, Role.OWNER))
    assert exc.value.details["code"] == code  # type: ignore[attr-defined]
    assert password not in str(exc.value.details)
    assert password not in exc.value.message
    assert world.certificates.rows == []


async def test_unknown_signatory_and_missing_certificate(world: World) -> None:
    with pytest.raises(NotFoundError) as exc:
        await world.service.upload(uuid.uuid4(), b"x", PASSWORD, user(world.ctx, Role.OWNER))
    assert exc.value.details == {"code": "signatory_not_found"}
    with pytest.raises(NotFoundError) as missing:
        await world.service.get(world.signatory_id)
    assert missing.value.details == {"code": "no_certificate"}
    with pytest.raises(NotFoundError):
        await world.service.remove(world.signatory_id)


async def test_certificate_writes_lock_the_signatory_first(world: World) -> None:
    """A first upload has no row to lock: the signatory's advisory lock is taken before the
    active certificate is read, so concurrent uploads queue instead of colliding on the
    one-active-per-signatory index."""
    key = f"lock {world.ctx.tenant_id}:signing:{world.signatory_id}"
    await upload(world)
    assert world.certificates.calls == [key, "active_for"]
    world.certificates.calls.clear()
    await world.service.remove(world.signatory_id)
    assert world.certificates.calls == [key, "active_for"]


async def test_remove_archives(world: World) -> None:
    await upload(world)
    await world.service.remove(world.signatory_id)
    assert world.certificates.rows[0].archived_at is not None
    assert world.audit.rows[-1]["action"] == "signing_certificate.removed"


# ---------------------------------------------------------------- who may sign


async def test_authorise_who_may_sign(world: World) -> None:
    doc = await stored_doc(world, pdf(), locked=False)
    sign = SignRequest(signatory_id=world.signatory_id)
    # No certificate yet.
    with pytest.raises(NotFoundError) as none:
        await world.service.authorise(doc.id, sign, user(world.ctx, Role.OWNER))
    assert none.value.details == {"code": "no_certificate"}
    await upload(world)
    # The signatory's linked member, and an owner, may sign.
    member = user(world.ctx, Role.OPERATIONS, world.member_id)
    assert (await world.service.authorise(doc.id, sign, member)).signatory.name == "Asha Rao"
    await world.service.authorise(doc.id, sign, user(world.ctx, Role.OWNER))
    # Anyone else may not, even an admin or a finance member who may finalise.
    for role in (Role.ADMIN, Role.FINANCE, Role.OPERATIONS):
        with pytest.raises(PermissionDeniedError) as denied:
            await world.service.authorise(doc.id, sign, user(world.ctx, role))
        assert denied.value.details == {"code": "not_signatory"}


async def test_authorise_refuses_expired_and_non_pdf(world: World) -> None:
    await upload(world)
    sign = SignRequest(signatory_id=world.signatory_id)
    html = await stored_doc(world, b"<html>invoice</html>", locked=False, mime="text/html")
    with pytest.raises(ConflictError) as not_pdf:
        await world.service.authorise(html.id, sign, user(world.ctx, Role.OWNER))
    assert not_pdf.value.details == {"code": "sign_requires_final"}
    world.certificates.rows[0].not_after = clock.now() - dt.timedelta(minutes=1)
    doc = await stored_doc(world, pdf(), locked=False)
    with pytest.raises(ConflictError) as expired:
        await world.service.authorise(doc.id, sign, user(world.ctx, Role.OWNER))
    assert expired.value.details["code"] == "certificate_expired"
    assert expired.value.details["revocation_checked"] is False


# ---------------------------------------------------------------- signing


async def test_never_signs_a_draft(world: World) -> None:
    read = await upload(world)
    doc = await stored_doc(world, pdf(), locked=False)
    plan = await world.service.authorise(
        doc.id, SignRequest(signatory_id=world.signatory_id), user(world.ctx, Role.OWNER)
    )
    with pytest.raises(ConflictError) as exc:
        await world.service.sign_finalised(doc.id, plan)
    assert exc.value.details == {"code": "sign_requires_final"}
    assert read.fingerprint_sha256
    assert len(world.documents.rows) == 1


async def test_sign_finalised_stores_the_next_signed_version(world: World) -> None:
    read = await upload(world)
    original = pdf()
    doc = await stored_doc(world, original, locked=True)
    plan = await world.service.authorise(
        doc.id,
        SignRequest(signatory_id=world.signatory_id, reason="Commercial invoice"),
        user(world.ctx, Role.OWNER),
    )
    signed, created = await world.service.sign_finalised(doc.id, plan)
    assert created
    assert signed.signed
    assert signed.version == 2
    assert signed.lineage_id == doc.lineage_id
    assert signed.supersedes_id == doc.id
    assert signed.locked_at == doc.locked_at
    assert signed.status == doc.status
    assert doc.is_current is False
    assert doc.signed is False
    # The finalised file is kept; the signed one is stored next to it.
    assert await world.storage.get(world.ctx, doc.storage_key) == original
    data = await world.storage.get(world.ctx, object_key(signed.sha256))
    [sig] = await LocalPdfSigner().verify_pdf(data)
    assert sig.valid
    assert sig.intact
    assert sig.covers_whole_document
    assert sig.certificate_fingerprint_sha256 == read.fingerprint_sha256
    audit = world.audit.rows[-1]
    assert audit["action"] == "document.signed"
    assert audit["changes"]["certificate_fingerprint_sha256"] == read.fingerprint_sha256
    assert world.events.rows[-1]["type"] == "document.signed"
    assert [t.task for t in world.queue.enqueued] == [RENDER_TASK]
    # Signatures: one on the signed version, none on the finalised one.
    [reported] = await world.service.signatures(signed.id)
    assert reported.valid
    assert reported.signer_name == "Asha Rao"
    assert await world.service.signatures(doc.id) == []
    # A repeated finalise does not sign the signed version again.
    again, created_again = await world.service.sign_finalised(signed.id, plan)
    assert (again.id, created_again) == (signed.id, False)


async def test_signatures_report_tampering(world: World) -> None:
    await upload(world)
    doc = await stored_doc(world, pdf(), locked=True)
    plan = await world.service.authorise(
        doc.id, SignRequest(signatory_id=world.signatory_id), user(world.ctx, Role.OWNER)
    )
    signed, _ = await world.service.sign_finalised(doc.id, plan)
    data = await world.storage.get(world.ctx, object_key(signed.sha256))
    bad = await stored_doc(world, tamper(data), locked=True)
    [sig] = await world.service.signatures(bad.id)
    assert sig.intact is False
    assert sig.valid is False


async def test_signatures_report_content_changed_after_signing(world: World) -> None:
    await upload(world)
    doc = await stored_doc(world, pdf(), locked=True)
    plan = await world.service.authorise(
        doc.id, SignRequest(signatory_id=world.signatory_id), user(world.ctx, Role.OWNER)
    )
    signed, _ = await world.service.sign_finalised(doc.id, plan)
    data = await world.storage.get(world.ctx, object_key(signed.sha256))
    forged = await stored_doc(world, swap_page_content(data), locked=True)
    [sig] = await world.service.signatures(forged.id)
    assert sig.intact is True
    assert sig.valid is False
    assert "illegal_modifications" in sig.problems


async def test_signed_version_takes_over_pages_and_fields(world: World) -> None:
    """A rendered finalised version hands its pages and fields to the signed version: nothing
    is rendered or read again (no render task, so no second AI reading)."""
    await upload(world)
    doc = await stored_doc(world, pdf(), locked=True)
    doc.page_count, doc.has_text_layer = 1, True
    world.signed_versions.pages[doc.id] = ["page 1"]
    world.signed_versions.fields[doc.id] = ["invoice.number"]
    plan = await world.service.authorise(
        doc.id, SignRequest(signatory_id=world.signatory_id), user(world.ctx, Role.OWNER)
    )
    signed, created = await world.service.sign_finalised(doc.id, plan)
    assert created
    assert world.signed_versions.pages[signed.id] == ["page 1"]
    assert world.signed_versions.fields[signed.id] == ["invoice.number"]
    assert signed.render_status == "ready"
    assert signed.page_count == 1
    assert signed.has_text_layer is True
    assert world.queue.enqueued == []


async def test_unrendered_finalised_version_is_rendered_after_signing(world: World) -> None:
    await upload(world)
    doc = await stored_doc(world, pdf(), locked=True)
    doc.render_status = "pending"
    plan = await world.service.authorise(
        doc.id, SignRequest(signatory_id=world.signatory_id), user(world.ctx, Role.OWNER)
    )
    signed, _ = await world.service.sign_finalised(doc.id, plan)
    assert signed.render_status == "pending"
    assert [t.task for t in world.queue.enqueued] == [RENDER_TASK]
    assert world.queue.enqueued[0].payload == {"document_id": str(signed.id)}
