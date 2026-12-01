"""KEK factory — FIELD_ENCRYPTION_PROVIDER=local | fake (fake: development/test only).

TODO(verify): an `aws_kms` adapter (GenerateDataKey/Decrypt with an in-process cache of unwrapped
data keys) arrives with the first AWS cell (ADR 0069); its API calls must be checked against the
current boto3 KMS docs before it is written.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.kms.base import KeyEncryptionKeys
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_key_encryption_keys(settings: Settings) -> KeyEncryptionKeys:
    match settings.field_encryption_provider:
        case "local":
            from app.clients.kms.local import LocalKeyEncryptionKeys, parse_keyring

            if settings.field_encryption_keys is None:
                raise ConfigError("FIELD_ENCRYPTION_PROVIDER=local needs FIELD_ENCRYPTION_KEYS")
            return LocalKeyEncryptionKeys(
                parse_keyring(settings.field_encryption_keys.get_secret_value())
            )
        case "fake" if settings.allows_fakes:
            from app.clients.kms.fake import fake_key_encryption_keys

            return fake_key_encryption_keys()
    raise ConfigError(
        f"Unsupported field encryption provider: {settings.field_encryption_provider!r}"
    )


@lru_cache
def get_key_encryption_keys() -> KeyEncryptionKeys:
    return build_key_encryption_keys(get_settings())
