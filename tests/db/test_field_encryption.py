"""Envelope encryption of bank details (ADR 0067): the cipher and the field predicate."""

from __future__ import annotations

import os
import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.clients.kms.local import LocalKeyEncryptionKeys
from app.db import field_encryption as fe
from app.db.field_encryption import (
    PREFIX,
    EnvelopeCipher,
    FieldDecryptionError,
    is_ciphertext,
    is_sensitive_field,
    value_aad,
)

TENANT = uuid.uuid4()
AAD = value_aad(TENANT, "document_fields", "value_text")


@pytest.fixture
def keks() -> LocalKeyEncryptionKeys:
    return LocalKeyEncryptionKeys({"k1": os.urandom(32)})


@pytest.fixture
def cipher(keks: LocalKeyEncryptionKeys) -> EnvelopeCipher:
    return EnvelopeCipher(keks)


@given(st.text(max_size=200))
def test_round_trip_any_text(text: str) -> None:
    c = EnvelopeCipher(LocalKeyEncryptionKeys({"k": bytes(32)}))
    token = c.encrypt(text, aad=AAD)
    assert token.startswith(PREFIX)
    assert c.decrypt(token, aad=AAD) == text


def test_ciphertext_hides_the_value_and_is_randomised(cipher: EnvelopeCipher) -> None:
    a = cipher.encrypt("DE89370400440532013000", aad=AAD)
    b = cipher.encrypt("DE89370400440532013000", aad=AAD)
    assert a != b
    assert "370400" not in a
    assert cipher.key_id_of(a) == "k1"


@pytest.mark.parametrize(
    "aad",
    [
        value_aad(uuid.uuid4(), "document_fields", "value_text"),
        value_aad(TENANT, "document_fields", "normalized"),
        value_aad(TENANT, "field_corrections", "value_text"),
    ],
)
def test_value_bound_to_tenant_table_and_column(cipher: EnvelopeCipher, aad: bytes) -> None:
    token = cipher.encrypt("secret", aad=AAD)
    with pytest.raises(FieldDecryptionError):
        cipher.decrypt(token, aad=aad)


def test_tampering_and_malformed_values_fail_closed(cipher: EnvelopeCipher) -> None:
    token = cipher.encrypt("secret", aad=AAD)
    flipped = token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]
    with pytest.raises(FieldDecryptionError):
        cipher.decrypt(flipped, aad=AAD)
    with pytest.raises(FieldDecryptionError):
        cipher.decrypt(PREFIX + "k1:onlytwo", aad=AAD)


def test_unknown_key_id_fails_closed(cipher: EnvelopeCipher) -> None:
    token = cipher.encrypt("secret", aad=AAD)
    other = EnvelopeCipher(LocalKeyEncryptionKeys({"k9": os.urandom(32)}))
    with pytest.raises(FieldDecryptionError):
        other.decrypt(token, aad=AAD)


def test_legacy_plaintext_reads_as_is(cipher: EnvelopeCipher) -> None:
    assert cipher.decrypt("DE00 1234", aad=AAD) == "DE00 1234"
    assert cipher.decrypt_json({"a": 1}, aad=AAD) == {"a": 1}


@pytest.mark.parametrize("value", ["DE00", {"iban": "DE00", "n": 1}, ["a", 2], 3.5, True])
def test_json_values_round_trip(cipher: EnvelopeCipher, value: object) -> None:
    token = cipher.encrypt_json(value, aad=AAD)
    assert is_ciphertext(token)
    assert cipher.decrypt_json(token, aad=AAD) == value


def test_data_key_is_reused_then_rotated(
    cipher: EnvelopeCipher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fe, "DEK_MAX_USES", 2)
    wrapped = [cipher.encrypt("x", aad=AAD).split(":")[3] for _ in range(3)]
    assert wrapped[0] == wrapped[1]
    assert wrapped[2] != wrapped[1]


def test_rotating_the_kek_wraps_new_data_keys_with_the_new_key() -> None:
    old_key = os.urandom(32)
    before = EnvelopeCipher(LocalKeyEncryptionKeys({"old": old_key}))
    token = before.encrypt("secret", aad=AAD)
    after = EnvelopeCipher(LocalKeyEncryptionKeys({"new": os.urandom(32), "old": old_key}))
    assert after.decrypt(token, aad=AAD) == "secret"
    assert after.key_id_of(after.encrypt("s", aad=AAD)) == "new"


def test_unwrapped_keys_are_cached(keks: LocalKeyEncryptionKeys) -> None:
    calls = 0
    original = keks.unwrap

    def counting(kid: str, wrapped: bytes, *, aad: bytes) -> bytes:
        nonlocal calls
        calls += 1
        return original(kid, wrapped, aad=aad)

    writer = EnvelopeCipher(keks)
    tokens = [writer.encrypt(str(i), aad=AAD) for i in range(5)]
    keks.unwrap = counting  # type: ignore[method-assign]
    reader = EnvelopeCipher(keks, cache_size=2)
    assert [reader.decrypt(t, aad=AAD) for t in tokens] == [str(i) for i in range(5)]
    assert calls == 1


@pytest.mark.parametrize(
    ("key", "sensitive"),
    [
        ("payment.beneficiary_account", True),
        ("bank.iban", True),
        ("party.bank_account", True),
        ("payment.account_number", True),
        ("goods.gross_weight_kg", False),
        ("lc.issuing_bank_bic", False),
        ("", False),
        (None, False),
    ],
)
def test_sensitive_field_predicate(key: str | None, sensitive: bool) -> None:
    assert is_sensitive_field(key) is sensitive


def test_install_is_idempotent() -> None:
    fe.install()
    fe.install()
    assert fe._installed
