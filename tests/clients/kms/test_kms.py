"""Key-encryption-key adapters (ADR 0067)."""

from __future__ import annotations

import base64
import os

import pytest
from pydantic import SecretStr

from app.clients.kms.base import KeyUnavailableError
from app.clients.kms.factory import build_key_encryption_keys
from app.clients.kms.fake import FAKE_KID, fake_key_encryption_keys
from app.clients.kms.local import LocalKeyEncryptionKeys, parse_keyring
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError


def _key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def test_parse_keyring_keeps_order_first_is_active() -> None:
    a, b = _key(), _key()
    ring = parse_keyring(f"k2:{a}, k1:{b}")
    assert list(ring) == ["k2", "k1"]
    assert LocalKeyEncryptionKeys(ring).active_kid == "k2"


@pytest.mark.parametrize(
    "spec",
    [
        "",
        "nokey",
        "k1:not-base64!!",
        f"k1:{base64.b64encode(b'short').decode()}",
        # Fixed key bytes: a random key would give every pytest-xdist worker a different test id.
        "bad kid:" + base64.b64encode(bytes(range(32))).decode(),
        "k1:{0},k1:{0}".format(base64.b64encode(bytes(range(32, 64))).decode()),
    ],
)
def test_parse_keyring_rejects_bad_specs(spec: str) -> None:
    with pytest.raises(ConfigError):
        parse_keyring(spec)


def test_wrap_unwrap_round_trip_and_rotation() -> None:
    old = parse_keyring(f"old:{_key()}")
    keks_old = LocalKeyEncryptionKeys(old)
    kid, wrapped = keks_old.wrap(b"d" * 32, aad=b"a")
    assert kid == "old"
    rotated = LocalKeyEncryptionKeys({"new": os.urandom(32), **old})
    assert rotated.active_kid == "new"
    assert rotated.unwrap("old", wrapped, aad=b"a") == b"d" * 32


def test_unwrap_refuses_unknown_kid_wrong_aad_and_tampering() -> None:
    keks = LocalKeyEncryptionKeys({"k": os.urandom(32)})
    kid, wrapped = keks.wrap(b"x" * 32, aad=b"a")
    with pytest.raises(KeyUnavailableError):
        keks.unwrap("other", wrapped, aad=b"a")
    with pytest.raises(KeyUnavailableError):
        keks.unwrap(kid, wrapped, aad=b"b")
    tampered = wrapped[:-1] + bytes([wrapped[-1] ^ 1])
    with pytest.raises(KeyUnavailableError):
        keks.unwrap(kid, tampered, aad=b"a")


def test_fake_key_is_stable_across_processes() -> None:
    a, b = fake_key_encryption_keys(), fake_key_encryption_keys()
    kid, wrapped = a.wrap(b"z" * 32, aad=b"")
    assert kid == FAKE_KID
    assert b.unwrap(kid, wrapped, aad=b"") == b"z" * 32


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_factory_local_needs_keys() -> None:
    with pytest.raises(ConfigError):
        build_key_encryption_keys(_settings(field_encryption_provider="local"))
    keks = build_key_encryption_keys(
        _settings(
            field_encryption_provider="local", field_encryption_keys=SecretStr(f"p1:{_key()}")
        )
    )
    assert keks.active_kid == "p1"


def test_factory_refuses_the_fake_key_in_production() -> None:
    with pytest.raises(ConfigError):
        build_key_encryption_keys(
            _settings(app_env=AppEnv.PRODUCTION, field_encryption_provider="fake")
        )
    with pytest.raises(ConfigError):
        build_key_encryption_keys(_settings(field_encryption_provider="vault"))
