"""Key-encryption-key port for envelope encryption (ADR 0067). Vendor-free.

A data key (DEK) encrypts field values; a key-encryption key (KEK) held here wraps the DEK. Only
wrapped DEKs are ever stored next to data. Calls are synchronous: they run inside ORM flush/load
events, and adapters cache so that a KMS round trip happens once per data key, not per value.
"""

from __future__ import annotations

from typing import Protocol


class KeyEncryptionKeys(Protocol):
    @property
    def active_kid(self) -> str:
        """The key id new data keys are wrapped with."""
        ...

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        """Wrap `dek` with the active key; returns (key id, wrapped bytes)."""
        ...

    def unwrap(self, kid: str, wrapped: bytes, *, aad: bytes) -> bytes:
        """Unwrap a data key wrapped by key `kid`. Raises `KeyUnavailableError` when the key id is
        unknown or the wrapped bytes don't authenticate."""
        ...


class KeyUnavailableError(Exception):
    """The key id is unknown here, or the wrapped key doesn't authenticate under it."""
