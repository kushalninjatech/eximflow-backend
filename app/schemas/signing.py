"""Signing certificates, signing on finalise and signature reports (DOC-06, ADR 0362)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.schemas.common import StrictModel

SignText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class SignRequest(StrictModel):
    """Sign the finalised PDF with this signatory's certificate (`POST /documents/{id}/finalize`).
    Only that signatory's linked member, or an owner, may sign."""

    signatory_id: uuid.UUID
    # Printed in the signature: why it was signed and where.
    reason: SignText | None = None
    location: SignText | None = None


class SigningCertificateRead(BaseModel):
    """A signatory's certificate: public facts only (the key never leaves the encrypted store)."""

    signatory_id: uuid.UUID
    subject: str
    issuer: str
    serial: str
    not_before: datetime
    not_after: datetime
    fingerprint_sha256: str
    expired: bool
    uploaded_at: datetime


class SignatureInfo(BaseModel):
    """One signature in a document's current file, checked offline.

    `valid`: the signed bytes are unchanged, the signature is cryptographically sound, the
    certificate was within its validity period at the signing time, and nothing appended after
    the signature changes the document beyond further signatures or form filling. No trust list
    is consulted and revocation is not checked (`revocation_checked: false`); `problems` says
    what was found or left unchecked (`modified_after_signing`, `signature_invalid`,
    `not_whole_document`, `illegal_modifications`, `certificate_not_valid_at_signing_time`,
    `chain_not_verified`, `revocation_not_checked`, `signature_unreadable`)."""

    model_config = ConfigDict(from_attributes=True)

    field_name: str
    signer_name: str | None
    signed_at: datetime | None
    valid: bool
    intact: bool
    covers_whole_document: bool
    certificate_subject: str | None
    certificate_fingerprint_sha256: str | None
    revocation_checked: bool
    problems: list[str]
