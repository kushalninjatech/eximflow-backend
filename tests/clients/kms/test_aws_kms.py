"""AWS KMS as the field-encryption KEK (ADR 0430), against a stubbed KMS (`botocore.stub.Stubber`).

One test per acceptance criterion of #87 at this layer (AC1-AC3, AC6), plus the cipher round trip,
the legacy keyring, and botocore's retry of throttled calls.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import boto3
import pytest
from botocore.awsrequest import AWSResponse
from botocore.exceptions import EndpointConnectionError
from botocore.stub import ANY, Stubber
from pydantic import SecretStr

from app.clients.kms.aws_kms import (
    CACHE_TTL_S,
    CLIENT_CONFIG,
    AwsKmsKeyEncryptionKeys,
    arn_for_kid,
    is_kms_kid,
    kid_for_arn,
    kms_client,
)
from app.clients.kms.base import KeyUnavailableError
from app.clients.kms.factory import build_key_encryption_keys
from app.clients.kms.local import LocalKeyEncryptionKeys
from app.core.config import Settings
from app.core.exceptions import ConfigError
from app.db.field_encryption import EnvelopeCipher, FieldDecryptionError, value_aad

if TYPE_CHECKING:
    from mypy_boto3_kms.client import KMSClient

ARN = "arn:aws:kms:ap-south-1:111122223333:key/1234abcd-12ab-34cd-56ef-1234567890ab"
OLD_ARN = "arn:aws:kms:ap-south-1:111122223333:key/0000abcd-12ab-34cd-56ef-1234567890ab"
ALIAS = "alias/eximflow-field"
AAD = b"eximflow:dek:v1"
DEK = bytes(range(32))
WRAPPED = b"kms-ciphertext-blob"


def _context(aad: bytes = AAD) -> dict[str, str]:
    return {"aad": base64.b64encode(aad).decode()}


def _client() -> KMSClient:
    return boto3.client(
        "kms",
        region_name="ap-south-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        config=CLIENT_CONFIG,
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def kms() -> Iterator[tuple[KMSClient, Stubber]]:
    client = _client()
    with Stubber(client) as stub:
        yield client, stub
        stub.assert_no_pending_responses()


def _keks(client: KMSClient, clock: Clock, **kw: Any) -> AwsKmsKeyEncryptionKeys:
    return AwsKmsKeyEncryptionKeys(client, ALIAS, monotonic=clock, **kw)


def _expect_encrypt(stub: Stubber, *, dek: bytes = DEK, arn: str = ARN) -> None:
    stub.add_response(
        "encrypt",
        {"CiphertextBlob": WRAPPED, "KeyId": arn, "EncryptionAlgorithm": "SYMMETRIC_DEFAULT"},
        {"KeyId": ALIAS, "Plaintext": dek, "EncryptionContext": _context()},
    )


def _expect_decrypt(stub: Stubber, *, arn: str = ARN, wrapped: bytes = WRAPPED) -> None:
    stub.add_response(
        "decrypt",
        {"Plaintext": DEK, "KeyId": arn, "EncryptionAlgorithm": "SYMMETRIC_DEFAULT"},
        {"CiphertextBlob": wrapped, "KeyId": arn, "EncryptionContext": _context()},
    )


# ---------------------------------------------------------------- AC1: wrap = Encrypt


def test_ac1_wrap_encrypts_with_the_aad_context_and_returns_the_key_arn(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, stub = kms
    keks = _keks(client, clock)
    _expect_encrypt(stub)
    kid, wrapped = keks.wrap(DEK, aad=AAD)
    assert wrapped == WRAPPED
    assert arn_for_kid(kid) == ARN
    # Stored inside `enc:v1:<kid>:...`, so no ':' in it; still the ARN, losslessly.
    assert ":" not in kid
    assert kid == kid_for_arn(ARN)
    assert is_kms_kid(kid)
    # The active key id is the ARN behind the configured alias, so the cipher keeps its data key.
    assert keks.active_kid == kid


def test_ac1_factory_builds_the_kms_adapter() -> None:
    keks = build_key_encryption_keys(
        _settings(
            field_encryption_provider="aws_kms",
            field_encryption_kms_key_id=ARN,
            field_encryption_kms_region="ap-south-1",
        )
    )
    assert isinstance(keks, AwsKmsKeyEncryptionKeys)
    assert keks.active_kid == kid_for_arn(ARN)


def test_the_client_uses_standard_retries_and_the_configured_region() -> None:
    client = kms_client(
        _settings(field_encryption_kms_key_id=ARN, field_encryption_kms_region="eu-central-1")
    )
    assert client.meta.region_name == "eu-central-1"
    # botocore normalises `max_attempts: 5` (retries) to 6 attempts in all.
    assert client.meta.config.retries == {"mode": "standard", "total_max_attempts": 6}


# ---------------------------------------------------------------- AC2: unwrap = Decrypt, cached


def test_ac2_unwrap_decrypts_with_key_id_and_context_then_serves_from_cache(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, stub = kms
    keks = _keks(client, clock)
    kid = kid_for_arn(ARN)
    _expect_decrypt(stub)
    assert keks.unwrap(kid, WRAPPED, aad=AAD) == DEK
    stub.assert_no_pending_responses()
    # A second unwrap of the same input within 15 minutes makes no KMS call (nothing is queued:
    # the stubber would raise on any call).
    clock.now += CACHE_TTL_S - 1
    assert keks.unwrap(kid, WRAPPED, aad=AAD) == DEK
    # After 15 minutes KMS is asked again (a key disabled meanwhile stops working).
    clock.now += 1
    _expect_decrypt(stub)
    assert keks.unwrap(kid, WRAPPED, aad=AAD) == DEK


def test_ac2_old_keys_keep_unwrapping_after_the_active_key_changes(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, stub = kms
    keks = _keks(client, clock)
    _expect_encrypt(stub)
    keks.wrap(DEK, aad=AAD)
    _expect_decrypt(stub, arn=OLD_ARN, wrapped=b"old-blob")
    assert keks.unwrap(kid_for_arn(OLD_ARN), b"old-blob", aad=AAD) == DEK


def test_the_cache_is_keyed_by_kid_wrapped_and_aad_and_bounded(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, stub = kms
    keks = _keks(client, clock, cache_size=1)
    kid = kid_for_arn(ARN)
    _expect_decrypt(stub)
    keks.unwrap(kid, WRAPPED, aad=AAD)
    # Another wrapped key is another entry (and evicts the first: size 1).
    _expect_decrypt(stub, wrapped=b"other-blob")
    keks.unwrap(kid, b"other-blob", aad=AAD)
    _expect_decrypt(stub)
    keks.unwrap(kid, WRAPPED, aad=AAD)
    # Another aad is never served from the cache.
    stub.add_client_error("decrypt", "InvalidCiphertextException", http_status_code=400)
    with pytest.raises(KeyUnavailableError):
        keks.unwrap(kid, WRAPPED, aad=b"another context")


# ---------------------------------------------------------------- AC3: failures


@pytest.mark.parametrize(
    "code",
    [
        "InvalidCiphertextException",  # context (aad) differs, or the blob was altered
        "IncorrectKeyException",  # KeyId is not the key that wrapped it
        "DisabledException",  # key disabled
        "KMSInvalidStateException",  # key pending deletion
        "NotFoundException",  # key deleted
        "AccessDeniedException",  # no kms:Decrypt
    ],
)
def test_ac3_kms_refusals_are_key_unavailable_and_not_cached(
    kms: tuple[KMSClient, Stubber], clock: Clock, code: str
) -> None:
    client, stub = kms
    keks = _keks(client, clock)
    stub.add_client_error(
        "decrypt",
        code,
        http_status_code=403 if code == "AccessDeniedException" else 400,
        expected_params={
            "CiphertextBlob": WRAPPED,
            "KeyId": ARN,
            "EncryptionContext": _context(b"other aad"),
        },
    )
    with pytest.raises(KeyUnavailableError, match=code):
        keks.unwrap(kid_for_arn(ARN), WRAPPED, aad=b"other aad")
    # Not cached: the next attempt asks KMS again.
    _expect_decrypt(stub)
    assert keks.unwrap(kid_for_arn(ARN), WRAPPED, aad=AAD) == DEK


@pytest.mark.parametrize(
    "code", ["DisabledException", "AccessDeniedException", "NotFoundException"]
)
def test_ac3_wrap_fails_closed(kms: tuple[KMSClient, Stubber], clock: Clock, code: str) -> None:
    client, stub = kms
    stub.add_client_error("encrypt", code, http_status_code=400)
    with pytest.raises(KeyUnavailableError):
        _keks(client, clock).wrap(DEK, aad=AAD)


def test_ac3_network_failure_is_key_unavailable(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    client = _client()

    def unreachable(**_: Any) -> Any:
        raise EndpointConnectionError(endpoint_url="https://kms.ap-south-1.amazonaws.com")

    monkeypatch.setattr(client, "decrypt", unreachable)
    with pytest.raises(KeyUnavailableError, match="EndpointConnectionError"):
        _keks(client, clock).unwrap(kid_for_arn(ARN), WRAPPED, aad=AAD)


def test_ac3_a_kid_that_is_not_a_kms_key_is_refused_without_a_call(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, _ = kms
    with pytest.raises(KeyUnavailableError):
        _keks(client, clock).unwrap("p1", WRAPPED, aad=AAD)


class _Raw:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def stream(self, **_: Any) -> Iterator[bytes]:
        yield self._body


def _http(status: int, body: dict[str, Any]) -> AWSResponse:
    return AWSResponse(
        "https://kms.ap-south-1.amazonaws.com/",
        status,
        {"Content-Type": "application/x-amz-json-1.1"},
        _Raw(json.dumps(body).encode()),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(("throttled", "ok"), [(2, True), (99, False)])
def test_throttling_is_retried_in_standard_mode_then_key_unavailable(
    monkeypatch: pytest.MonkeyPatch, clock: Clock, throttled: int, ok: bool
) -> None:
    # Answered at the HTTP layer (`before-send`), so botocore's real retry handler runs; no sleeps.
    monkeypatch.setattr("botocore.endpoint.time.sleep", lambda _s: None)
    client = _client()
    calls: list[str] = []

    def send(**_: Any) -> AWSResponse:
        calls.append("x")
        if len(calls) <= throttled:
            return _http(400, {"__type": "ThrottlingException", "message": "Rate exceeded"})
        return _http(
            200,
            {
                "KeyId": ARN,
                "Plaintext": base64.b64encode(DEK).decode(),
                "EncryptionAlgorithm": "SYMMETRIC_DEFAULT",
            },
        )

    client.meta.events.register("before-send.kms.Decrypt", send)
    keks = _keks(client, clock)
    if ok:
        assert keks.unwrap(kid_for_arn(ARN), WRAPPED, aad=AAD) == DEK
        assert len(calls) == throttled + 1
    else:
        with pytest.raises(KeyUnavailableError, match="ThrottlingException"):
            keks.unwrap(kid_for_arn(ARN), WRAPPED, aad=AAD)
        assert len(calls) == 6  # the call and 5 retries


# ---------------------------------------------------------------- the cipher on top (ADR 0067)


def test_envelope_cipher_round_trip_through_kms_and_aad_binding(
    kms: tuple[KMSClient, Stubber], clock: Clock
) -> None:
    client, stub = kms
    stub.add_response(
        "encrypt",
        {"CiphertextBlob": WRAPPED, "KeyId": ARN},
        {"KeyId": ALIAS, "Plaintext": ANY, "EncryptionContext": _context()},
    )
    cipher = EnvelopeCipher(_keks(client, clock))
    aad = value_aad("t1", "party_bank_accounts", "iban")
    first = cipher.encrypt("DE89370400440532013000", aad=aad)
    second = cipher.encrypt("GB82WEST12345698765432", aad=aad)  # same data key: no second call
    assert cipher.key_id_of(first) == kid_for_arn(ARN)
    stub.assert_no_pending_responses()
    # A fresh process (new cipher, new adapter) unwraps once via KMS, then decrypts both.
    dek = _dek_of(cipher)
    reader_client = _client()
    with Stubber(reader_client) as reader_stub:
        reader_stub.add_response(
            "decrypt",
            {"Plaintext": dek, "KeyId": ARN},
            {"CiphertextBlob": WRAPPED, "KeyId": ARN, "EncryptionContext": _context()},
        )
        reader = EnvelopeCipher(_keks(reader_client, clock))
        assert reader.decrypt(first, aad=aad) == "DE89370400440532013000"
        assert reader.decrypt(second, aad=aad) == "GB82WEST12345698765432"
        with pytest.raises(FieldDecryptionError):
            reader.decrypt(first, aad=value_aad("t2", "party_bank_accounts", "iban"))
        reader_stub.assert_no_pending_responses()


def _dek_of(cipher: EnvelopeCipher) -> bytes:
    current = cipher._current
    assert current is not None
    return current.key


# ---------------------------------------------------------------- legacy keyring (migration)


def test_factory_keeps_the_configured_keyring_for_unwrapping_old_values() -> None:
    key = os.urandom(32)
    old = LocalKeyEncryptionKeys({"p1": key})
    kid, wrapped = old.wrap(DEK, aad=AAD)
    keks = build_key_encryption_keys(
        _settings(
            field_encryption_provider="aws_kms",
            field_encryption_kms_key_id=ARN,
            field_encryption_kms_region="ap-south-1",
            field_encryption_keys=SecretStr(f"p1:{base64.b64encode(key).decode()}"),
        )
    )
    assert keks.unwrap(kid, wrapped, aad=AAD) == DEK
    with pytest.raises(KeyUnavailableError):
        keks.unwrap("p2", wrapped, aad=AAD)


# ---------------------------------------------------------------- AC6: configuration


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


@pytest.mark.parametrize("key_id", [None, "", "   "])
def test_ac6_aws_kms_without_a_key_id_is_a_config_error(key_id: str | None) -> None:
    with pytest.raises(ConfigError, match="FIELD_ENCRYPTION_KMS_KEY_ID"):
        build_key_encryption_keys(
            _settings(
                field_encryption_provider="aws_kms",
                field_encryption_kms_key_id=key_id,
                field_encryption_kms_region="ap-south-1",
            )
        )


def test_aws_kms_without_any_region_is_a_config_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    with pytest.raises(ConfigError, match="REGION"):
        build_key_encryption_keys(
            _settings(field_encryption_provider="aws_kms", field_encryption_kms_key_id=ARN)
        )
