"""A fixed, public development/test KEK. Refused outside development and test (factory)."""

from __future__ import annotations

import hashlib

from app.clients.kms.local import LocalKeyEncryptionKeys

FAKE_KID = "dev"


def fake_key_encryption_keys() -> LocalKeyEncryptionKeys:
    return LocalKeyEncryptionKeys(
        {FAKE_KID: hashlib.sha256(b"eximflow-development-only-field-key").digest()}
    )
