"""Signing certificates (tenant-scoped, ADR 0362).

The PKCS#12 archive is sealed here, on the way in, and opened here, only when a document is
signed: the ORM row always holds ciphertext, so loading a row never decrypts key material.
"""

from __future__ import annotations

import base64
import uuid

from sqlalchemy import select

from app.db.field_encryption import get_field_cipher, value_aad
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
