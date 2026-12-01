"""Tally bridge key format, hashing and parsing (ADR 0115)."""

from __future__ import annotations

import re

import pytest

from app.core import bridge_keys


def test_generated_key_has_the_documented_shape() -> None:
    key = bridge_keys.generate()
    assert re.fullmatch(r"eftb_[a-z2-7]{16}\.[A-Za-z0-9_-]{43}", key.token)
    assert key.token.startswith(f"eftb_{key.key_id}.")
    assert key.hint == f"eftb_{key.key_id}"
    assert re.fullmatch(r"[0-9a-f]{64}", key.secret_hash)


def test_keys_are_unique_and_hash_the_whole_token() -> None:
    keys = [bridge_keys.generate() for _ in range(50)]
    assert len({k.key_id for k in keys}) == 50
    assert len({k.secret_hash for k in keys}) == 50
    assert all(bridge_keys.matches(k.token, k.secret_hash) for k in keys)
    assert not bridge_keys.matches(keys[0].token, keys[1].secret_hash)


def test_the_secret_is_never_part_of_the_hint_or_hash_input_alone() -> None:
    key = bridge_keys.generate()
    secret = key.token.split(".", 1)[1]
    assert secret not in key.hint
    assert bridge_keys.hash_token(secret) != key.secret_hash


def test_parse_round_trip_and_whitespace() -> None:
    key = bridge_keys.generate()
    parsed = bridge_keys.parse(f"  {key.token}\n")
    assert parsed is not None
    assert parsed.key_id == key.key_id
    assert parsed.token == key.token


@pytest.mark.parametrize(
    "token",
    [
        "",
        "eftb_",
        "eftb_abcdefghijklmnop",
        "eftb_ABCDEFGHIJKLMNOP.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",  # upper-case id
        "eftb_abcdefghijklmno1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",  # 1 isn't base32
        "eftb_abcdefghijklmnop.short",
        "eftb_abcdefghijklmnop.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.extra",
        "fake:org:user",
        "Bearer eftb_abcdefghijklmnop.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1In0.c2ln",
    ],
)
def test_parse_refuses_anything_else(token: str) -> None:
    assert bridge_keys.parse(token) is None


def test_looks_like_bridge_key() -> None:
    assert bridge_keys.looks_like_bridge_key(bridge_keys.generate().token)
    assert not bridge_keys.looks_like_bridge_key("fake:org:user")
