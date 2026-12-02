"""Workspace API key format (ADR 0146): generation, hashing, parsing, IP allow-lists. Pure."""

from __future__ import annotations

import hashlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core import api_keys
from app.core.permissions import Permission
from app.core.platform_constants import (
    ALWAYS_GRANTED,
    SCOPE_PERMISSIONS,
    ApiScope,
    scope_permissions,
)


def test_generated_keys_parse_and_match_their_hash_only() -> None:
    key = api_keys.generate()
    assert key.token.startswith("efk_")
    assert key.hint == f"efk_{key.key_id}"
    assert key.secret_hash == hashlib.sha256(key.token.encode()).hexdigest()
    assert key.token not in key.secret_hash
    parsed = api_keys.parse(key.token)
    assert parsed is not None
    assert parsed.key_id == key.key_id
    assert api_keys.matches(parsed.token, key.secret_hash)
    other = api_keys.generate()
    assert not api_keys.matches(other.token, key.secret_hash)


def test_keys_are_unique() -> None:
    keys = {api_keys.generate().token for _ in range(200)}
    assert len(keys) == 200


def test_parse_accepts_surrounding_whitespace() -> None:
    key = api_keys.generate()
    parsed = api_keys.parse(f"  {key.token}\n")
    assert parsed is not None
    assert parsed.token == key.token


@pytest.mark.parametrize(
    "token",
    [
        "",
        "efk_",
        "eftb_abcdefghijklmnop.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "efk_ABCDEFGHIJKLMNOP.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "efk_abcdefghijklmnop.short",
        "efk_abcdefghijklmnop.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA.extra",
        "fake:org:user",
        "eyJhbGciOiJSUzI1NiJ9.e30.sig",
    ],
)
def test_malformed_tokens_never_parse(token: str) -> None:
    assert api_keys.parse(token) is None


@given(st.text(max_size=80))
def test_random_text_never_parses_unless_it_is_shaped_like_a_key(text: str) -> None:
    parsed = api_keys.parse(text)
    if parsed is not None:
        assert parsed.token.startswith("efk_")
        assert len(parsed.token) == 4 + 16 + 1 + 43


def test_looks_like_api_key_tells_keys_from_sign_in_tokens() -> None:
    assert api_keys.looks_like_api_key(api_keys.generate().token)
    assert not api_keys.looks_like_api_key("fake:org:user")
    assert not api_keys.looks_like_api_key("eyJhbGciOi")


def test_normalise_networks_dedupes_orders_and_widens_bare_addresses() -> None:
    assert api_keys.normalise_networks(
        ["203.0.113.7", "198.51.100.0/24", "203.0.113.7/32", "2001:db8::/32"]
    ) == ["198.51.100.0/24", "203.0.113.7/32", "2001:db8::/32"]
    # Host bits are dropped rather than refused.
    assert api_keys.normalise_networks(["198.51.100.9/24"]) == ["198.51.100.0/24"]


@pytest.mark.parametrize("value", ["not-an-ip", "300.1.1.1", "1.2.3.4/40", ""])
def test_normalise_networks_refuses_garbage(value: str) -> None:
    with pytest.raises(ValueError, match=r".+"):
        api_keys.normalise_networks([value])


@pytest.mark.parametrize(
    ("ip", "allow", "ok"),
    [
        ("203.0.113.7", [], True),
        (None, [], True),
        ("203.0.113.7", ["203.0.113.0/24"], True),
        ("203.0.114.7", ["203.0.113.0/24"], False),
        ("2001:db8::1", ["2001:db8::/32"], True),
        ("2001:db9::1", ["2001:db8::/32"], False),
        (None, ["203.0.113.0/24"], False),
        ("unknown", ["203.0.113.0/24"], False),
        ("203.0.113.7", ["2001:db8::/32"], False),
    ],
)
def test_ip_allowed(ip: str | None, allow: list[str], ok: bool) -> None:
    assert api_keys.ip_allowed(ip, allow) is ok


def test_scope_permissions_always_grant_tenant_read_and_never_management() -> None:
    granted = scope_permissions(frozenset(ApiScope))
    assert granted >= ALWAYS_GRANTED
    forbidden = {
        Permission.MEMBERS_MANAGE,
        Permission.INTEGRATIONS_MANAGE,
        Permission.SETTINGS_MANAGE,
        Permission.WORKSPACE_DATA,
        Permission.APPROVALS_DECIDE,
        Permission.FINANCE_WRITE,
        Permission.BANK_REVEAL,
        Permission.BANK_WRITE,
        Permission.BANK_VERIFY,
        Permission.AUTOMATIONS_MANAGE,
        Permission.TENANT_MANAGE,
    }
    assert not granted & forbidden
    assert set(SCOPE_PERMISSIONS) == set(ApiScope)


def test_read_scopes_never_grant_writes() -> None:
    writes = {Permission.TRADE_WRITE, Permission.MASTER_WRITE, Permission.DOCUMENTS_WRITE}
    for scope in ApiScope:
        if scope.value.endswith(":read"):
            assert not SCOPE_PERMISSIONS[scope] & writes, scope
