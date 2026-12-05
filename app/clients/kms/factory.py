"""KEK factory — FIELD_ENCRYPTION_PROVIDER=local | fake | aws_kms (fake: development/test only).

`aws_kms` (ADR 0430) needs FIELD_ENCRYPTION_KMS_KEY_ID; when FIELD_ENCRYPTION_KEYS is also set,
that keyring keeps unwrapping values written before the move to KMS (it never wraps), until
`scripts/rewrap_field_keys.py --from local --to aws_kms --apply` has re-wrapped them.

TODO(verify): run an `aws_kms` adapter round trip (Encrypt, Decrypt, a disabled key) against the
first cell's real KMS key and task role (ADR 0069); so far it has only met a stubbed KMS (ADR 0430).
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.kms.base import KeyEncryptionKeys
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def _keyring(settings: Settings) -> KeyEncryptionKeys | None:
    from app.clients.kms.local import LocalKeyEncryptionKeys, parse_keyring

    spec = settings.field_encryption_keys
    if spec is None or not spec.get_secret_value().strip():
        return None
    return LocalKeyEncryptionKeys(parse_keyring(spec.get_secret_value()))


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
        case "aws_kms":
            from app.clients.kms.aws_kms import AwsKmsKeyEncryptionKeys, kms_client

            key_id = (settings.field_encryption_kms_key_id or "").strip()
            if not key_id:
                raise ConfigError(
                    "FIELD_ENCRYPTION_PROVIDER=aws_kms needs FIELD_ENCRYPTION_KMS_KEY_ID"
                )
            return AwsKmsKeyEncryptionKeys(kms_client(settings), key_id, legacy=_keyring(settings))
    raise ConfigError(
        f"Unsupported field encryption provider: {settings.field_encryption_provider!r}"
    )


@lru_cache
def get_key_encryption_keys() -> KeyEncryptionKeys:
    return build_key_encryption_keys(get_settings())
