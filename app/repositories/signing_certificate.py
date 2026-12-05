"""Signing certificates (tenant-scoped, ADR 0362), and what a signed version takes over from
the finalised one.

The PKCS#12 archive is sealed here, on the way in, and opened here, only when a document is
signed: the ORM row always holds ciphertext, so loading a row never decrypts key material.
"""

from __future__ import annotations

import base64
import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import new_id
from app.db.base import Base
from app.db.field_encryption import get_field_cipher, value_aad
from app.models.document import Document, DocumentField, DocumentPage, FieldEvidence
from app.models.signing_certificate import SigningCertificate
from app.repositories.base import BaseRepository

TABLE = "signing_certificates"
COLUMN = "encrypted_pkcs12"


def seal_pkcs12(tenant_id: uuid.UUID, archive: bytes) -> bytes:
    """Field-encrypt an archive for `signing_certificates.encrypted_pkcs12` of this tenant."""
    token = get_field_cipher().encrypt(
        base64.b64encode(archive).decode("ascii"), aad=value_aad(tenant_id, TABLE, COLUMN)
    )
    return token.encode("ascii")


def open_pkcs12(tenant_id: uuid.UUID, sealed: bytes) -> bytes:
    """The archive back, in memory. Raises `FieldDecryptionError` if it was moved or tampered
    with (the associated data binds it to its tenant, table and column)."""
    text = get_field_cipher().decrypt(
        sealed.decode("ascii"), aad=value_aad(tenant_id, TABLE, COLUMN)
    )
    return base64.b64decode(text)


class SigningCertificateRepository(BaseRepository[SigningCertificate]):
    model = SigningCertificate

    async def lock_key(self, key: str) -> None:
        """Serialise writers of one signatory's certificate for the rest of the transaction (the
        key carries the tenant's id, so tenants never wait on each other). A row lock can't do
        it for a first upload: there is no row yet, so two concurrent uploads would both insert
        and one would hit the one-active-per-signatory index."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
        )

    async def active_for(
        self, signatory_id: uuid.UUID, *, lock: bool = False
    ) -> SigningCertificate | None:
        stmt = select(SigningCertificate).where(
            SigningCertificate.signatory_id == signatory_id,
            SigningCertificate.archived_at.is_(None),
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_sealed(self, row: SigningCertificate, archive: bytes) -> SigningCertificate:
        row.encrypted_pkcs12 = seal_pkcs12(row.tenant_id, archive)
        return await self.add(row)

    def open_material(self, row: SigningCertificate) -> bytes:
        return open_pkcs12(row.tenant_id, row.encrypted_pkcs12)


class SignedVersionRepository:
    """Copies what a finalised version already has (rendered pages, fields and their evidence)
    onto its signed version (ADR 0362). Signing appends an invisible signature as an incremental
    update, so the pages and the text the fields were read from are the same; copying spares a
    second rendering and a second paid AI reading that could re-extract different values."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def carry_over(self, source: Document, target: Document) -> int:
        """Copy `source`'s pages, fields and evidence to `target`. Returns the pages copied (0:
        nothing was copied, `source` has no rendered pages)."""
        pages = list(
            (
                await self.db.execute(
                    select(DocumentPage)
                    .where(DocumentPage.document_id == source.id)
                    .order_by(DocumentPage.page_number)
                )
            ).scalars()
        )
        if not pages:
            return 0
        fields = list(
            (
                await self.db.execute(
                    select(DocumentField).where(DocumentField.document_id == source.id)
                )
            ).scalars()
        )
        evidence: list[FieldEvidence] = []
        if fields:
            evidence = list(
                (
                    await self.db.execute(
                        select(FieldEvidence).where(
                            FieldEvidence.document_field_id.in_([f.id for f in fields])
                        )
                    )
                ).scalars()
            )
        new_ids = {f.id: new_id() for f in fields}
        rows: list[Base] = [
            DocumentPage(
                id=new_id(),
                tenant_id=target.tenant_id,
                document_id=target.id,
                page_number=p.page_number,
                image_key=p.image_key,
                width_px=p.width_px,
                height_px=p.height_px,
                has_text_layer=p.has_text_layer,
                words=p.words,
            )
            for p in pages
        ]
        rows += [
            DocumentField(
                id=new_ids[f.id],
                tenant_id=target.tenant_id,
                document_id=target.id,
                field_key=f.field_key,
                row_index=f.row_index,
                value_text=f.value_text,
                normalized=f.normalized,
                status=f.status,
                confidence=f.confidence,
                model=f.model,
                prompt_version=f.prompt_version,
                ai_run_id=f.ai_run_id,
                reviewed_by=f.reviewed_by,
                reviewed_at=f.reviewed_at,
                created_by=f.created_by,
                updated_by=f.updated_by,
            )
            for f in fields
        ]
        self.db.add_all(rows)
        await self.db.flush()  # fields before the evidence that points at them
        self.db.add_all(
            [
                FieldEvidence(
                    id=new_id(),
                    tenant_id=target.tenant_id,
                    document_field_id=new_ids[e.document_field_id],
                    page_number=e.page_number,
                    x0=e.x0,
                    y0=e.y0,
                    x1=e.x1,
                    y1=e.y1,
                    boxes=e.boxes,
                    quote=e.quote,
                    source=e.source,
                    reader_model=e.reader_model,
                )
                for e in evidence
            ]
        )
        await self.db.flush()
        return len(pages)
