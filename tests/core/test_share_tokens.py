"""Share-link tokens (ADR 0391): format, hashing, constant-time match and strict parsing."""

from __future__ import annotations

import hashlib
import re

import pytest

from app.core import share_tokens
from app.core.share_tokens import SHARE_TOKEN_PREFIX, generate, hash_token, hint, matches, parse

FORMAT = re.compile(r"^shl_[a-z2-7]{16}\.[A-Za-z0-9_-]{43}$")


def test_generate_has_the_documented_format() -> None:
    new = generate()
    assert FORMAT.fullmatch(new.token)
    assert new.token.startswith(SHARE_TOKEN_PREFIX)
    assert new.token == f"shl_{new.key_id}.{new.token.split('.', 1)[1]}"
    assert len(new.key_id) == 16


def test_generate_stores_only_the_sha256_of_the_whole_token() -> None:
    new = generate()
    assert new.secret_hash == hashlib.sha256(new.token.encode()).hexdigest()
    assert len(new.secret_hash) == 64
    assert new.token not in new.secret_hash


def test_generate_is_random() -> None:
    tokens = {generate().token for _ in range(50)}
    key_ids = {t.split(".")[0] for t in tokens}
    assert len(tokens) == 50
    assert len(key_ids) == 50


def test_hint_is_the_last_four_characters() -> None:
    new = generate()
    assert new.hint == new.token[-4:]
    assert hint("shl_abc.XYZ9Qa2") == "9Qa2"


def test_hash_token_is_deterministic() -> None:
    assert hash_token("shl_x") == hash_token("shl_x")
    assert hash_token("shl_x") != hash_token("shl_y")


def test_matches_accepts_the_right_token_only() -> None:
    new = generate()
    assert matches(new.token, new.secret_hash)
    assert not matches(new.token + "x", new.secret_hash)
    assert not matches(generate().token, new.secret_hash)


def test_matches_rejects_non_ascii_without_raising() -> None:
    assert not matches("shl_é", hash_token("shl_e"))


def test_matches_uses_a_constant_time_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    def spy(a: str, b: str) -> bool:
        calls.append((a, b))
        return a == b

    monkeypatch.setattr(share_tokens.hmac, "compare_digest", spy)
    new = generate()
    assert matches(new.token, new.secret_hash)
    assert calls == [(new.secret_hash, new.secret_hash)]


def test_parse_round_trips_a_generated_token() -> None:
    new = generate()
    parsed = parse(f"  {new.token}\n")
    assert parsed is not None
    assert parsed.key_id == new.key_id
    assert parsed.token == new.token


@pytest.mark.parametrize(
    "junk",
    [
        "",
        "shl_",
        "efk_abcdefghijklmnop." + "a" * 43,  # an API key, not a share token
        "shl_ABCDEFGHIJKLMNOP." + "a" * 43,  # key id must be lowercase base32
        "shl_abcdefghijklmno1." + "a" * 43,  # 1 is not base32
        "shl_abcdefghijklmnop." + "a" * 42,  # secret too short
        "shl_abcdefghijklmnop." + "a" * 44,  # secret too long
        "shl_abcdefghijklmnop" + "a" * 44,  # no separator
        "shl_abcdefghijklmnop." + "a" * 42 + "!",  # not base64url
        "shl_abcdefghijklmnop." + "a" * 43 + "\x00",
        "Bearer shl_abcdefghijklmnop." + "a" * 43,
    ],
)
def test_parse_rejects_junk(junk: str) -> None:
    assert parse(junk) is None
