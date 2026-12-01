"""KEKs from configuration (FIELD_ENCRYPTION_KEYS): `kid:base64(32 bytes)[,kid:...]`; the first is
active, the rest only unwrap (rotation). For development, single-host deployments and the period
before a cell's KMS adapter exists (ADR 0067, 0069). Keys come from the secret manager as env."""

from __future__ import annotations

import base64
import binascii
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.clients.kms.base import KeyUnavailableError
from app.core.exceptions import ConfigError

_KID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
NONCE_BYTES = 12


def parse_keyring(spec: str) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for item in (p.strip() for p in spec.split(",")):
        if not item:
            continue
        kid, sep, encoded = item.partition(":")
        if not sep or not _KID.fullmatch(kid):
            raise ConfigError("FIELD_ENCRYPTION_KEYS entries look like kid:base64key")
        try:
            key = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ConfigError(f"field encryption key {kid!r} is not base64") from None
        if len(key) != 32:
            raise ConfigError(f"field encryption key {kid!r} must be 32 bytes (AES-256)")
        if kid in keys:
            raise ConfigError(f"field encryption key id {kid!r} is repeated")
        keys[kid] = key
    if not keys:
        raise ConfigError("FIELD_ENCRYPTION_KEYS is empty")
    return keys


class LocalKeyEncryptionKeys:
    """AES-256-GCM key wrapping with keys held in memory."""

    def __init__(self, keyring: dict[str, bytes]) -> None:
        if not keyring:
            raise ConfigError("no field encryption keys")
        self._keys = dict(keyring)
        self._active = next(iter(keyring))

    @property
    def active_kid(self) -> str:
        return self._active

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        nonce = os.urandom(NONCE_BYTES)
        sealed = AESGCM(self._keys[self._active]).encrypt(nonce, dek, aad)
        return self._active, nonce + sealed

    def unwrap(self, kid: str, wrapped: bytes, *, aad: bytes) -> bytes:
        key = self._keys.get(kid)
        if key is None:
            raise KeyUnavailableError(f"unknown key id {kid!r}")
        try:
            return AESGCM(key).decrypt(wrapped[:NONCE_BYTES], wrapped[NONCE_BYTES:], aad)
        except InvalidTag:
            raise KeyUnavailableError(f"wrapped key does not authenticate under {kid!r}") from None
