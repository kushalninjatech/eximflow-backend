"""Field-level envelope encryption of bank details at rest (ADR 0067, BUILD_PROMPT §12).

What is encrypted: the values of sensitive canonical fields (beneficiary account / IBAN / account
number) wherever they are stored — `document_fields.value_text` + `normalized`, the before/after
values in `field_corrections`, and the quoted span in `field_evidence` — and every identifying
field of company and party bank accounts (`company_bank_accounts`, `party_bank_accounts`,
ADR 0079). Everything else is stored as
before. Code above the repositories never sees ciphertext: ORM events encrypt on flush and decrypt
on load, so services and checks read plaintext from the row objects as they always did.

Format: ``enc:v1:<kid>:<wrapped DEK>:<nonce + AES-256-GCM ciphertext>`` (base64url parts). The data
key (DEK) is random per process and rotated every `DEK_MAX_USES` values; the KEK that wraps it comes
from the `KeyEncryptionKeys` port. The associated data binds each value to its tenant, table and
column, so a ciphertext copied to another tenant's row or another column does not decrypt.

Values written before encryption existed (no prefix) are read as they are, and are encrypted the
next time their row is written (`scripts/reencrypt_fields.py` does all of them, and re-wraps after a
key rotation).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import event, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapper, object_session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key

from app.clients.kms.base import KeyEncryptionKeys, KeyUnavailableError
from app.clients.kms.factory import get_key_encryption_keys

PREFIX = "enc:v1:"
DEK_MAX_USES = 1 << 20
_DEK_AAD = b"eximflow:dek:v1"
_NONCE = 12

# Canonical fields whose values are bank details. The canonical-field registry marks them
# `is_sensitive`; an integration test keeps the two in step.
SENSITIVE_FIELD_KEYS = frozenset({"payment.beneficiary_account"})
_SENSITIVE_SUFFIXES = ("beneficiary_account", "bank_account", "account_number", ".iban")


def is_sensitive_field(field_key: str | None) -> bool:
    if not field_key:
        return False
    return field_key in SENSITIVE_FIELD_KEYS or field_key.endswith(_SENSITIVE_SUFFIXES)


class FieldDecryptionError(Exception):
    """A stored value didn't decrypt: unknown key id, tampering, or a value moved between rows."""


def is_ciphertext(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def value_aad(tenant_id: uuid.UUID | str, table: str, column: str) -> bytes:
    return f"eximflow:field:v1:{tenant_id}:{table}.{column}".encode()


@dataclass
class _DataKey:
    kid: str
    wrapped: bytes
    key: bytes
    uses: int = 0


class EnvelopeCipher:
    """Encrypts strings with a per-process data key wrapped by the KEK port. Thread-safe."""

    def __init__(self, keks: KeyEncryptionKeys, *, cache_size: int = 256) -> None:
        self._keks = keks
        self._lock = threading.Lock()
        self._current: _DataKey | None = None
        self._unwrapped: OrderedDict[tuple[str, bytes], bytes] = OrderedDict()
        self._cache_size = cache_size

    def _data_key(self) -> _DataKey:
        with self._lock:
            current = self._current
            if (
                current is None
                or current.uses >= DEK_MAX_USES
                or current.kid != self._keks.active_kid
            ):
                key = AESGCM.generate_key(bit_length=256)
                kid, wrapped = self._keks.wrap(key, aad=_DEK_AAD)
                current = self._current = _DataKey(kid, wrapped, key)
            current.uses += 1
            return current

    def _unwrap(self, kid: str, wrapped: bytes) -> bytes:
        cache_key = (kid, wrapped)
        with self._lock:
            if cache_key in self._unwrapped:
                self._unwrapped.move_to_end(cache_key)
                return self._unwrapped[cache_key]
        try:
            key = self._keks.unwrap(kid, wrapped, aad=_DEK_AAD)
        except KeyUnavailableError as exc:
            raise FieldDecryptionError(str(exc)) from None
        with self._lock:
            self._unwrapped[cache_key] = key
            while len(self._unwrapped) > self._cache_size:
                self._unwrapped.popitem(last=False)
        return key

    def encrypt(self, plaintext: str, *, aad: bytes) -> str:
        dk = self._data_key()
        nonce = os.urandom(_NONCE)
        sealed = AESGCM(dk.key).encrypt(nonce, plaintext.encode(), aad)
        return f"{PREFIX}{dk.kid}:{_b64e(dk.wrapped)}:{_b64e(nonce + sealed)}"

    def decrypt(self, token: str, *, aad: bytes) -> str:
        if not is_ciphertext(token):
            return token
        try:
            kid, wrapped_b64, body_b64 = token[len(PREFIX) :].split(":")
            wrapped, body = _b64d(wrapped_b64), _b64d(body_b64)
        except (ValueError, binascii.Error):
            raise FieldDecryptionError("malformed encrypted value") from None
        key = self._unwrap(kid, wrapped)
        try:
            return AESGCM(key).decrypt(body[:_NONCE], body[_NONCE:], aad).decode()
        except InvalidTag:
            raise FieldDecryptionError("encrypted value does not authenticate") from None

    def key_id_of(self, token: str) -> str | None:
        return token[len(PREFIX) :].split(":", 1)[0] if is_ciphertext(token) else None

    # JSON columns: the whole JSON value becomes one encrypted string.
    def encrypt_json(self, value: Any, *, aad: bytes) -> str:
        return self.encrypt(json.dumps(value, separators=(",", ":"), sort_keys=True), aad=aad)

    def decrypt_json(self, value: Any, *, aad: bytes) -> Any:
        if not is_ciphertext(value):
            return value
        return json.loads(self.decrypt(value, aad=aad))


@lru_cache
def get_field_cipher() -> EnvelopeCipher:
    return EnvelopeCipher(get_key_encryption_keys())


# ---------------------------------------------------------------- ORM wiring


@dataclass(frozen=True)
class EncryptedColumns:
    table: str
    text_columns: tuple[str, ...]
    json_columns: tuple[str, ...]
    # Decides per row whether its values are sensitive (encrypt on write).
    is_sensitive: Callable[[Any, Connection], bool]

    @property
    def columns(self) -> tuple[str, ...]:
        return self.text_columns + self.json_columns


_PLAINTEXT_ATTR = "_eximflow_plaintext"


def _encrypt_row(spec: EncryptedColumns, target: Any, connection: Connection) -> None:
    if not spec.is_sensitive(target, connection):
        return
    cipher = get_field_cipher()
    saved: dict[str, Any] = {}
    for column in spec.columns:
        value = getattr(target, column)
        if value is None or is_ciphertext(value):
            continue
        aad = value_aad(target.tenant_id, spec.table, column)
        saved[column] = value
        if column in spec.json_columns:
            setattr(target, column, cipher.encrypt_json(value, aad=aad))
        else:
            setattr(target, column, cipher.encrypt(value, aad=aad))
    if saved:
        target.__dict__[_PLAINTEXT_ATTR] = saved


def _restore_plaintext(target: Any) -> None:
    saved = target.__dict__.pop(_PLAINTEXT_ATTR, None)
    for column, value in (saved or {}).items():
        set_committed_value(target, column, value)


def _decrypt_row(spec: EncryptedColumns, target: Any, attrs: Iterable[str] | None = None) -> None:
    wanted = spec.columns if attrs is None else tuple(a for a in attrs if a in spec.columns)
    cipher: EnvelopeCipher | None = None
    for column in wanted:
        value = target.__dict__.get(column)
        if not is_ciphertext(value):
            continue
        cipher = cipher or get_field_cipher()
        aad = value_aad(target.tenant_id, spec.table, column)
        if column in spec.json_columns:
            set_committed_value(target, column, cipher.decrypt_json(value, aad=aad))
        else:
            set_committed_value(target, column, cipher.decrypt(value, aad=aad))


def register(model: type[Any], spec: EncryptedColumns) -> None:
    @event.listens_for(model, "before_insert")
    @event.listens_for(model, "before_update")
    def _before(_: Mapper[Any], connection: Connection, target: Any) -> None:
        _encrypt_row(spec, target, connection)

    @event.listens_for(model, "after_insert")
    @event.listens_for(model, "after_update")
    def _after(_: Mapper[Any], __: Connection, target: Any) -> None:
        _restore_plaintext(target)

    @event.listens_for(model, "load")
    def _load(target: Any, _: Any) -> None:
        _decrypt_row(spec, target)

    @event.listens_for(model, "refresh")
    def _refresh(target: Any, _: Any, attrs: Iterable[str] | None) -> None:
        _decrypt_row(spec, target, attrs)


_installed = False


def install() -> None:
    """Register the events on the document field models. Idempotent; called by `app.models`."""
    global _installed
    if _installed:
        return
    from app.models.document import DocumentField, FieldCorrection, FieldEvidence

    def by_key(target: Any, _: Connection) -> bool:
        return is_sensitive_field(target.field_key)

    def evidence_field_key(target: Any, connection: Connection) -> bool:
        session = object_session(target)
        if session is not None:
            parent = session.identity_map.get(identity_key(DocumentField, target.document_field_id))
            if parent is not None:
                return is_sensitive_field(parent.field_key)
        key = connection.execute(
            select(DocumentField.field_key).where(DocumentField.id == target.document_field_id)
        ).scalar_one_or_none()
        return is_sensitive_field(key)

    register(
        DocumentField, EncryptedColumns("document_fields", ("value_text",), ("normalized",), by_key)
    )
    register(
        FieldCorrection,
        EncryptedColumns(
            "field_corrections",
            ("previous_value", "new_value"),
            ("previous_normalized", "new_normalized"),
            by_key,
        ),
    )
    register(FieldEvidence, EncryptedColumns("field_evidence", ("quote",), (), evidence_field_key))

    # Company and party bank accounts (ADR 0079): every identifying field, on every row.
    from app.models.company import BANK_SECRET_COLUMNS, CompanyBankAccount
    from app.models.party_bank import PartyBankAccount

    def always(_: Any, __: Connection) -> bool:
        return True

    register(
        CompanyBankAccount,
        EncryptedColumns("company_bank_accounts", (*BANK_SECRET_COLUMNS, "ad_code"), (), always),
    )
    register(
        PartyBankAccount, EncryptedColumns("party_bank_accounts", BANK_SECRET_COLUMNS, (), always)
    )

    # Webhook signing secrets (ADR 0147): we sign with them, so they are kept, encrypted.
    from app.models.platform_access import WebhookSubscription

    register(
        WebhookSubscription,
        EncryptedColumns("webhook_subscriptions", ("secret", "previous_secret"), (), always),
    )

    # --- #663 onboarding import (ADR 0724): bank proposals' values, edits and evidence.
    from app.models.onboarding_import import OnboardingProposal

    def is_bank(target: Any, _: Connection) -> bool:
        return bool(target.kind == "company_bank_account")

    register(
        OnboardingProposal,
        EncryptedColumns("onboarding_proposals", (), ("values", "edits", "evidence"), is_bank),
    )
    # --- end #663
    _installed = True
