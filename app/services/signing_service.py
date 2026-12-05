"""Signing certificates, signing finalised PDFs and reporting signatures (DOC-06, ADR 0362).

- A settings manager uploads a signatory's PKCS#12 with its password. It is opened once, checked
  (readable, has a private key allowed to sign, not expired) and stored re-serialised without the
  password, sealed by field encryption; only public metadata is readable afterwards.
- Signing happens only on finalise (`DocumentEditorService.finalize_and_sign`): `authorise`
  checks who signs with which certificate before the document is locked, `sign_finalised` signs
  the locked file and stores it as the next version of the same lineage (`signed: true`).
- `signatures` reports the signatures in a document's current file.

Key material exists in plaintext only in memory, between `open_material` and the signer's return.
It never reaches logs, problem details, audit rows or events: those carry the certificate's
fingerprint, subject and the signatory.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.clients.queue.base import TaskQueue
from app.clients.signing.base import (
    CertificateDetails,
    CertificateUnreadableError,
    PdfSigner,
    PdfUnreadableError,
    SigningFailedError,
    SigningMaterial,
    open_pkcs12,
)
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import Role, TaskQueueName
from app.core.document_constants import RenderStatus
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.files import sha256_hex
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.field_encryption import FieldDecryptionError
from app.models.document import Document
from app.models.signing_certificate import SigningCertificate
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.document import DocumentRepository
from app.repositories.identity import TenantRepository
from app.repositories.signing_certificate import (
    SignedVersionRepository,
    SigningCertificateRepository,
)
from app.schemas.auth import CurrentUser
from app.schemas.document import DocumentRead
from app.schemas.signing import SignatureInfo, SigningCertificateRead, SignRequest
from app.services.cost_visibility import ensure_document_visible
from app.services.document_service import RENDER_TASK, object_key

log = get_logger(__name__)

CERT_SUBJECT = "signing_certificate"
DOC_SUBJECT = "document"
PDF = "application/pdf"


@dataclass
class SigningRepositories:
    certificates: SigningCertificateRepository
    documents: DocumentRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    costs: CostDocumentRepository
    signed_versions: SignedVersionRepository


@dataclass(frozen=True)
class Signatory:
    id: uuid.UUID
    name: str
    membership_id: uuid.UUID | None


@dataclass(frozen=True)
class SigningPlan:
    """Who signs with which certificate; checked before the document is locked."""

    signatory: Signatory
    certificate_id: uuid.UUID
    fingerprint_sha256: str
    reason: str | None
    location: str | None


def _read(row: SigningCertificate) -> SigningCertificateRead:
    return SigningCertificateRead(
        signatory_id=row.signatory_id,
        subject=row.subject,
        issuer=row.issuer,
        serial=row.serial,
        not_before=row.not_before,
        not_after=row.not_after,
        fingerprint_sha256=row.fingerprint_sha256,
        expired=row.not_after <= clock.now(),
        uploaded_at=row.created_at,
    )


def _invalid(reason: str) -> UnprocessableError:
    return UnprocessableError(
        copy.SIGNING["certificate_invalid"],
        details={"code": "certificate_invalid", "reason": reason},
    )


def _expired(not_after: Any) -> ConflictError:
    return ConflictError(
        copy.SIGNING["certificate_expired"].format(date=not_after.date().isoformat()),
        details={"code": "certificate_expired", "revocation_checked": False},
    )


class SigningService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: SigningRepositories,
        *,
        storage: ObjectStorage,
        queue: TaskQueue,
        signer: Callable[[], PdfSigner],
        costs_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._storage = storage
        self._queue = queue
        # Built on first use, so a request that signs nothing never needs a signer.
        self._signer_factory = signer
        self._costs_visible = costs_visible

    # ================================================================ certificates

    async def upload(
        self, signatory_id: uuid.UUID, data: bytes, password: str, actor: CurrentUser
    ) -> SigningCertificateRead:
        signatory = await self._signatory(signatory_id)
        if not data:
            raise BadRequestError(copy.SIGNING["certificate_empty"])
        try:
            opened = open_pkcs12(data, password)
        except CertificateUnreadableError as exc:
            raise _invalid(str(exc)) from None
        details = opened.details
        self._check_usable(details)
        await self._lock_signatory(signatory)
        previous = await self._r.certificates.active_for(signatory.id, lock=True)
        now = clock.now()
        if previous is not None:
            previous.archived_at = now
            await self._r.certificates.flush()
        row = await self._r.certificates.add_sealed(
            SigningCertificate(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                signatory_id=signatory.id,
                subject=details.subject,
                issuer=details.issuer,
                serial=details.serial,
                not_before=details.not_before,
                not_after=details.not_after,
                fingerprint_sha256=details.fingerprint_sha256,
                uploaded_by=actor.user_id,
            ),
            opened.material.pkcs12,
        )
        await self._r.certificates.refresh(row)
        public = self._public(details, signatory)
        await self._r.audit.record(
            self._ctx,
            action="signing_certificate.uploaded",
            subject_type=CERT_SUBJECT,
            subject_id=row.id,
            summary=copy.SIGNING["uploaded"].format(name=signatory.name)[:500],
            changes={
                **public,
                "replaced_fingerprint_sha256": (
                    previous.fingerprint_sha256 if previous is not None else None
                ),
            },
        )
        await self._r.events.append(
            self._ctx,
            type="signing_certificate.uploaded",
            subject_type=CERT_SUBJECT,
            subject_id=row.id,
            payload=public,
        )
        return _read(row)

    async def get(self, signatory_id: uuid.UUID) -> SigningCertificateRead:
        signatory = await self._signatory(signatory_id)
        return _read(await self._certificate(signatory))

    async def remove(self, signatory_id: uuid.UUID) -> None:
        """Archive the signatory's certificate (records are archived, never deleted). Its
        ciphertext stays sealed; nothing signs with it again."""
        signatory = await self._signatory(signatory_id)
        await self._lock_signatory(signatory)
        row = await self._r.certificates.active_for(signatory.id, lock=True)
        if row is None:
            raise self._no_certificate(signatory)
        row.archived_at = clock.now()
        await self._r.certificates.flush()
        await self._r.audit.record(
            self._ctx,
            action="signing_certificate.removed",
            subject_type=CERT_SUBJECT,
            subject_id=row.id,
            summary=copy.SIGNING["removed"].format(name=signatory.name)[:500],
            changes={
                "signatory_id": str(signatory.id),
                "fingerprint_sha256": row.fingerprint_sha256,
                "archived_at": {"from": None, "to": row.archived_at.isoformat()},
            },
        )
        await self._r.events.append(
            self._ctx,
            type="signing_certificate.removed",
            subject_type=CERT_SUBJECT,
            subject_id=row.id,
            payload={
                "signatory_id": str(signatory.id),
                "fingerprint_sha256": row.fingerprint_sha256,
            },
        )

    # ================================================================ signing

    async def authorise(
        self, document_id: uuid.UUID, sign: SignRequest, actor: CurrentUser
    ) -> SigningPlan:
        """Everything that can refuse a signature, checked before the document is locked: the
        signatory, the caller (that signatory's member or an owner), the certificate, and the
        file (a PDF; drafts are never signed, only the version finalise locks)."""
        signatory = await self._signatory(sign.signatory_id)
        if actor.role != Role.OWNER and (
            signatory.membership_id is None or signatory.membership_id != actor.membership_id
        ):
            raise PermissionDeniedError(
                copy.SIGNING["not_signatory"].format(name=signatory.name),
                details={"code": "not_signatory"},
            )
        row = await self._certificate(signatory)
        self._check_usable_row(row)
        doc = await self._document(document_id)
        if doc.mime_type != PDF:
            raise self._requires_final()
        return SigningPlan(
            signatory=signatory,
            certificate_id=row.id,
            fingerprint_sha256=row.fingerprint_sha256,
            reason=sign.reason,
            location=sign.location,
        )

    async def sign_finalised(
        self, document_id: uuid.UUID, plan: SigningPlan
    ) -> tuple[DocumentRead, bool]:
        """Sign the finalised version and store the result as the next version of its lineage,
        locked and `signed`. Returns (current version, whether it was signed now). A current
        version that is already signed is returned as it is (a repeated finalise signs once)."""
        documents = self._r.documents
        doc = await self._document(document_id, lock=True)
        if doc.locked_at is None or doc.mime_type != PDF:
            raise self._requires_final()
        if not doc.is_current:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_current"], details={"code": "not_current"}
            )
        if doc.signed:
            return DocumentRead.model_validate(doc), False
        row = await self._r.certificates.active_for(plan.signatory.id)
        if row is None or row.id != plan.certificate_id:
            raise self._no_certificate(plan.signatory)
        self._check_usable_row(row)
        original = await self._storage.get(self._ctx, doc.storage_key)
        signed = await self._sign(row, original, plan)

        tenant = self._ctx.tenant_id
        await documents.lock_key(f"{tenant}:lineage:{doc.lineage_id}")
        sha = sha256_hex(signed)
        key = object_key(sha)
        if not await documents.sha_exists(sha):
            await self._storage.put(self._ctx, key, signed, PDF)
        actor = self._ctx.actor_id
        doc.is_current = False
        doc.updated_by = actor
        await documents.flush()
        reason = copy.SIGNING["signed_reason"].format(name=plan.signatory.name)
        new = await documents.add(
            Document(
                id=new_id(),
                tenant_id=tenant,
                lineage_id=doc.lineage_id,
                version=doc.version + 1,
                is_current=True,
                supersedes_id=doc.id,
                document_type_code=doc.document_type_code,
                source=doc.source,
                status=doc.status,
                shipment_id=doc.shipment_id,
                sales_order_id=doc.sales_order_id,
                purchase_order_id=doc.purchase_order_id,
                quotation_id=doc.quotation_id,
                doc_number=doc.doc_number,
                issued_on=doc.issued_on,
                received_at=doc.received_at,
                received_via_message_id=doc.received_via_message_id,
                issuer_party_id=doc.issuer_party_id,
                issuer_name=doc.issuer_name,
                storage_key=key,
                sha256=sha,
                mime_type=PDF,
                size_bytes=len(signed),
                original_filename=doc.original_filename,
                render_status=RenderStatus.PENDING.value,
                locked_at=doc.locked_at,
                locked_by=doc.locked_by,
                revision_reason=reason,
                signed=True,
                created_by=actor,
                updated_by=actor,
            )
        )
        carried = await self._carry_over(doc, new)
        await documents.refresh(new)
        signed_fields = {
            "signatory_id": str(plan.signatory.id),
            "certificate_fingerprint_sha256": row.fingerprint_sha256,
            "certificate_subject": row.subject,
            "supersedes_id": str(doc.id),
            "version": new.version,
        }
        await self._r.audit.record(
            self._ctx,
            action="document.signed",
            subject_type=DOC_SUBJECT,
            subject_id=new.id,
            summary=copy.SIGNING["signed"].format(name=plan.signatory.name)[:500],
            changes=signed_fields,
        )
        await self._r.events.append(
            self._ctx,
            type="document.signed",
            subject_type=DOC_SUBJECT,
            subject_id=new.id,
            payload={
                **signed_fields,
                "lineage_id": str(new.lineage_id),
                "document_type_code": new.document_type_code,
                "shipment_id": str(new.shipment_id) if new.shipment_id else None,
            },
        )
        if not carried:
            # Not rendered yet: rendered like any new version. A received file is then read once
            # on this version (it was never read on the finalised one).
            await self._queue.enqueue(
                RENDER_TASK, self._ctx, {"document_id": str(new.id)}, queue=TaskQueueName.INGEST
            )
        return DocumentRead.model_validate(new), True

    async def _carry_over(self, doc: Document, new: Document) -> bool:
        """The signed version shows exactly what the finalised one does (the signature is
        invisible, appended as an incremental update), so it takes over the finalised version's
        rendered pages, fields and evidence instead of being rendered and read again: no second
        paid AI reading of a locked document, and checks keep their values (ADR 0362). False
        when there is nothing rendered to take over."""
        if doc.render_status != RenderStatus.READY.value:
            return False
        pages = await self._r.signed_versions.carry_over(doc, new)
        if pages == 0:
            return False
        new.render_status = RenderStatus.READY.value
        new.render_error = None
        new.page_count = doc.page_count or pages
        new.has_text_layer = doc.has_text_layer
        new.rendered_at = clock.now()
        await self._r.documents.flush()
        return True

    async def _sign(self, row: SigningCertificate, pdf: bytes, plan: SigningPlan) -> bytes:
        try:
            archive = self._r.certificates.open_material(row)
        except (FieldDecryptionError, ValueError):
            log.warning("signing_certificate_unavailable", certificate_id=str(row.id))
            raise ConflictError(
                copy.SIGNING["certificate_unavailable"],
                details={"code": "certificate_unavailable"},
            ) from None
        material = SigningMaterial(archive, row.fingerprint_sha256)
        try:
            return await self._signer().sign_pdf(
                pdf,
                material,
                reason=plan.reason,
                location=plan.location,
                signer_name=plan.signatory.name,
            )
        except PdfUnreadableError:
            raise UnprocessableError(
                copy.SIGNING["pdf_unreadable"], details={"code": "pdf_unreadable"}
            ) from None
        except SigningFailedError as exc:
            log.warning("document_signing_failed", reason=str(exc), certificate_id=str(row.id))
            raise UnprocessableError(
                copy.SIGNING["signing_failed"], details={"code": "signing_failed"}
            ) from None

    # ================================================================ verification

    async def signatures(self, document_id: uuid.UUID) -> list[SignatureInfo]:
        """The signatures in the document's file ([] for a file that isn't a PDF)."""
        doc = await self._document(document_id)
        if doc.mime_type != PDF:
            return []
        data = await self._storage.get(self._ctx, doc.storage_key)
        try:
            found = await self._signer().verify_pdf(data)
        except PdfUnreadableError:
            raise UnprocessableError(
                copy.SIGNING["pdf_unreadable"], details={"code": "pdf_unreadable"}
            ) from None
        return [SignatureInfo.model_validate(s) for s in found]

    # ================================================================ helpers

    def _signer(self) -> PdfSigner:
        return self._signer_factory()

    async def _lock_signatory(self, signatory: Signatory) -> None:
        """Certificate writes for one signatory, one at a time (first uploads included)."""
        await self._r.certificates.lock_key(f"{self._ctx.tenant_id}:signing:{signatory.id}")

    async def _signatory(self, signatory_id: uuid.UUID) -> Signatory:
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        for raw in (tenant.signatories if tenant is not None else None) or []:
            if str(raw.get("id")) == str(signatory_id):
                member = raw.get("membership_id")
                return Signatory(
                    id=signatory_id,
                    name=str(raw.get("name") or ""),
                    membership_id=uuid.UUID(str(member)) if member else None,
                )
        raise NotFoundError(
            copy.SIGNING["signatory_not_found"],
            details={"code": "signatory_not_found"},
            context={"signatory_id": str(signatory_id)},
        )

    async def _certificate(self, signatory: Signatory) -> SigningCertificate:
        row = await self._r.certificates.active_for(signatory.id)
        if row is None:
            raise self._no_certificate(signatory)
        return row

    async def _document(self, document_id: uuid.UUID, *, lock: bool = False) -> Document:
        doc = await self._r.documents.get_doc(document_id, lock=lock)
        if doc is None:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        await ensure_document_visible(self._r.costs, doc.id, costs_visible=self._costs_visible)
        return doc

    @staticmethod
    def _no_certificate(signatory: Signatory) -> NotFoundError:
        return NotFoundError(
            copy.SIGNING["no_certificate"],
            details={"code": "no_certificate"},
            context={"signatory_id": str(signatory.id)},
        )

    @staticmethod
    def _requires_final() -> ConflictError:
        return ConflictError(
            copy.SIGNING["sign_requires_final"], details={"code": "sign_requires_final"}
        )

    @staticmethod
    def _check_usable(details: CertificateDetails) -> None:
        if not details.can_sign:
            raise _invalid("no_signing_usage")
        now = clock.now()
        if details.not_after <= now:
            raise _expired(details.not_after)
        if details.not_before > now:
            raise UnprocessableError(
                copy.SIGNING["certificate_not_yet_valid"].format(
                    date=details.not_before.date().isoformat()
                ),
                details={"code": "certificate_invalid", "reason": "not_yet_valid"},
            )

    @staticmethod
    def _check_usable_row(row: SigningCertificate) -> None:
        now = clock.now()
        if row.not_after <= now:
            raise _expired(row.not_after)
        if row.not_before > now:
            raise UnprocessableError(
                copy.SIGNING["certificate_not_yet_valid"].format(
                    date=row.not_before.date().isoformat()
                ),
                details={"code": "certificate_invalid", "reason": "not_yet_valid"},
            )

    @staticmethod
    def _public(details: CertificateDetails, signatory: Signatory) -> dict[str, Any]:
        return {
            "signatory_id": str(signatory.id),
            "subject": details.subject,
            "issuer": details.issuer,
            "serial": details.serial,
            "not_before": details.not_before.isoformat(),
            "not_after": details.not_after.isoformat(),
            "fingerprint_sha256": details.fingerprint_sha256,
        }


__all__ = ["SigningPlan", "SigningRepositories", "SigningService"]
