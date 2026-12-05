"""AWS KMS as the key-encryption key for field encryption (ADR 0430, amends ADR 0067).

`wrap` = KMS `Encrypt` of the data key under FIELD_ENCRYPTION_KMS_KEY_ID with the encryption context
`{"aad": base64(aad)}`; `unwrap` = KMS `Decrypt` with `KeyId` = the key that wrapped it and the same
context. No key material sits in configuration: credentials come from boto3's default chain (the
task role in a cell, ADR 0069).

The key id is the key ARN KMS returns from `Encrypt`, stored next to the wrapped key so values keep
decrypting after the active key changes. The stored form replaces every ``:`` with ``~``
(`kid_for_arn`), because ``:`` separates the parts of an encrypted value
(``enc:v1:<kid>:<wrapped>:<ciphertext>``, `app/db/field_encryption.py`). An ARN never contains
``~`` and a configured-keyring kid (`[A-Za-z0-9_-]`) never starts with ``arn~``, so the two kinds
can't be confused.

Unwrapped data keys are cached in this process only (LRU, 1024 entries, 15 minutes from the KMS
call), so a KMS round trip happens once per data key. Data keys are never logged.

Revocation is not bounded by that TTL. `EnvelopeCipher` (`app/db/field_encryption.py`) keeps its
own LRU of unwrapped data keys in front of this adapter, with no TTL, and its current data key keeps
encrypting new values with no KMS call (up to 2^20 values). A key disabled or a grant revoked in KMS
therefore takes effect in a running process only when it restarts or the cipher evicts that data
key: revoking access means restarting the cell's processes (ADR 0430, Consequences).

API checked 2026-12-06 against https://docs.aws.amazon.com/kms/latest/APIReference/API_Encrypt.html,
https://docs.aws.amazon.com/kms/latest/APIReference/API_Decrypt.html,
https://docs.aws.amazon.com/kms/latest/APIReference/CommonErrors.html and
https://docs.aws.amazon.com/boto3/latest/guide/retries.html (boto3/botocore 1.44.15).
"""

from __future__ import annotations

import base64
import hashlib
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoRegionError

from app.clients.kms.base import KeyEncryptionKeys, KeyUnavailableError
from app.core.config import Settings
from app.core.exceptions import ConfigError
from app.core.logging import get_logger

if TYPE_CHECKING:
    from mypy_boto3_kms.client import KMSClient

log = get_logger("kms")

KID_PREFIX = "arn~"
CACHE_SIZE = 1024
CACHE_TTL_S = 15 * 60
# Throttling, 5xx and connection errors are retried with backoff (standard mode: 1 call + 5
# retries); anything still failing, and every other KMS error, is `KeyUnavailableError`.
CLIENT_CONFIG = Config(
    retries={"mode": "standard", "max_attempts": 5},
    connect_timeout=2,
    read_timeout=5,
)
# The KMS errors that mean "this key can't be used for this wrapped key", for the log only: every
# failure maps to `KeyUnavailableError` (callers fail closed).
KEY_ERRORS = frozenset(
    {
        "NotFoundException",
        "InvalidCiphertextException",
        "IncorrectKeyException",
        "AccessDeniedException",
        "KMSInvalidStateException",
        "DisabledException",
    }
)


def kid_for_arn(arn: str) -> str:
    """The stored key id of a KMS key ARN (no ``:``, see the module docstring)."""
    return arn.replace(":", "~")


def is_kms_kid(kid: str) -> bool:
    return kid.startswith(KID_PREFIX) and ":" not in kid


def arn_for_kid(kid: str) -> str:
    return kid.replace("~", ":")


def encryption_context(aad: bytes) -> dict[str, str]:
    return {"aad": base64.b64encode(aad).decode("ascii")}


def kms_client(settings: Settings) -> KMSClient:
    # A session of its own: region and credentials resolved now, not from a shared default session.
    try:
        return boto3.session.Session().client(
            "kms", region_name=settings.field_encryption_kms_region or None, config=CLIENT_CONFIG
        )
    except NoRegionError:
        raise ConfigError(
            "FIELD_ENCRYPTION_PROVIDER=aws_kms needs FIELD_ENCRYPTION_KMS_REGION or AWS_REGION"
        ) from None


class _UnwrappedKeys:
    """LRU of unwrapped data keys with a TTL counted from the KMS call. Thread-safe."""

    def __init__(self, size: int, ttl_s: float, monotonic: Callable[[], float]) -> None:
        self._size = size
        self._ttl_s = ttl_s
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._items: OrderedDict[tuple[str, bytes, bytes], tuple[float, bytes]] = OrderedDict()

    @staticmethod
    def key(kid: str, wrapped: bytes, aad: bytes) -> tuple[str, bytes, bytes]:
        return kid, hashlib.sha256(wrapped).digest(), hashlib.sha256(aad).digest()

    def get(self, key: tuple[str, bytes, bytes]) -> bytes | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, dek = item
            if self._monotonic() >= expires:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return dek

    def put(self, key: tuple[str, bytes, bytes], dek: bytes) -> None:
        with self._lock:
            self._items[key] = (self._monotonic() + self._ttl_s, dek)
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


class AwsKmsKeyEncryptionKeys(KeyEncryptionKeys):
    """Data keys wrapped by one KMS key; any KMS key that ever wrapped one still unwraps it.

    `legacy`: a configured keyring (FIELD_ENCRYPTION_KEYS) that unwraps values written before the
    move to KMS, until `scripts/rewrap_field_keys.py` has re-wrapped them. It never wraps.
    """

    def __init__(
        self,
        client: KMSClient,
        key_id: str,
        *,
        legacy: KeyEncryptionKeys | None = None,
        cache_size: int = CACHE_SIZE,
        cache_ttl_s: float = CACHE_TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not key_id.strip():
            raise ConfigError("FIELD_ENCRYPTION_PROVIDER=aws_kms needs FIELD_ENCRYPTION_KMS_KEY_ID")
        self._client = client
        self._key_id = key_id.strip()
        self._legacy = legacy
        self._cache = _UnwrappedKeys(cache_size, cache_ttl_s, monotonic)
        # The configured id until the first `Encrypt` names the key ARN behind it.
        self._active = kid_for_arn(self._key_id)

    @property
    def active_kid(self) -> str:
        return self._active

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        try:
            resp = self._client.encrypt(
                KeyId=self._key_id, Plaintext=dek, EncryptionContext=encryption_context(aad)
            )
        except (ClientError, BotoCoreError) as exc:
            raise self._unavailable("Encrypt", self._key_id, exc) from None
        kid = kid_for_arn(resp["KeyId"])
        self._active = kid
        return kid, resp["CiphertextBlob"]

    def unwrap(self, kid: str, wrapped: bytes, *, aad: bytes) -> bytes:
        if not is_kms_kid(kid):
            if self._legacy is not None:
                return self._legacy.unwrap(kid, wrapped, aad=aad)
            raise KeyUnavailableError(f"key id {kid!r} is not a KMS key")
        cache_key = _UnwrappedKeys.key(kid, wrapped, aad)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        arn = arn_for_kid(kid)
        try:
            resp = self._client.decrypt(
                CiphertextBlob=wrapped, KeyId=arn, EncryptionContext=encryption_context(aad)
            )
        except (ClientError, BotoCoreError) as exc:
            raise self._unavailable("Decrypt", arn, exc) from None
        dek = resp["Plaintext"]
        self._cache.put(cache_key, dek)
        return dek

    @staticmethod
    def _unavailable(operation: str, key: str, exc: Exception) -> KeyUnavailableError:
        code = (
            str(exc.response.get("Error", {}).get("Code", "ClientError"))
            if isinstance(exc, ClientError)
            else type(exc).__name__
        )
        log.warning(
            "kms_key_unavailable",
            operation=operation,
            key=key,
            code=code,
            key_error=code in KEY_ERRORS,
        )
        # The key ARN (it holds the AWS account id) stays in the log line above; the message can
        # reach error bodies via `FieldDecryptionError(str(exc))`.
        return KeyUnavailableError(f"KMS {operation} failed: {code}")
