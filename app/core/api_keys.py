"""Workspace API keys (ADR 0146): format, generation, hashing, parsing. Pure.

The same design as the Tally bridge keys (ADR 0115): a key is `efk_<key_id>.<secret>`.

- `key_id`: 16 lowercase base32 characters (80 random bits). Public: shown in lists and logs, and
  how the API finds the key (and its workspace) before anything else is known.
- `secret`: 43 base64url characters (256 random bits). Shown once, never stored: the database keeps
  the SHA-256 of the whole token. A slow password hash buys nothing against 256 random bits, and
  `hmac.compare_digest` keeps the comparison constant-time.

The `efk_` prefix lets secret scanners recognise a leaked key and lets the API tell a key from a
sign-in token without trying to verify it as a JWT.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass

from app.core.platform_constants import API_KEY_PREFIX

_KEY = re.compile(r"^efk_(?P<key_id>[a-z2-7]{16})\.(?P<secret>[A-Za-z0-9_-]{43})$")


@dataclass(frozen=True)
class NewApiKey:
    key_id: str
    token: str  # the whole key, shown to the person once
    secret_hash: str

    @property
    def hint(self) -> str:
        """What lists show: the prefix and the public id, never the secret."""
        return hint(self.key_id)


@dataclass(frozen=True)
class ParsedApiKey:
    key_id: str
    token: str


def hint(key_id: str) -> str:
    return f"{API_KEY_PREFIX}{key_id}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def generate() -> NewApiKey:
    key_id = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()
    secret = secrets.token_urlsafe(32)
    token = f"{API_KEY_PREFIX}{key_id}.{secret}"
    return NewApiKey(key_id=key_id, token=token, secret_hash=hash_token(token))


def parse(token: str) -> ParsedApiKey | None:
    """The key's parts, or None when it can't be an API key (no lookup is made then)."""
    match = _KEY.fullmatch(token.strip())
    if match is None:
        return None
    return ParsedApiKey(key_id=match.group("key_id"), token=match.group(0))


def matches(token: str, secret_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), secret_hash)


def looks_like_api_key(token: str) -> bool:
    return token.strip().startswith(API_KEY_PREFIX)


def normalise_networks(values: Iterable[str]) -> list[str]:
    """CIDR blocks (a bare address is a /32 or /128), deduplicated, in a stable order. Raises
    ValueError on anything that isn't an address or network."""
    networks = {ipaddress.ip_network(v.strip(), strict=False) for v in values}
    return [str(n) for n in sorted(networks, key=lambda n: (n.version, n))]


def ip_allowed(ip: str | None, allowlist: Iterable[str]) -> bool:
    """True when the list is empty or `ip` falls in one of its networks. An unparseable client
    address never matches a non-empty list."""
    networks = list(allowlist)
    if not networks:
        return True
    if ip is None:
        return False
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(n, strict=False) for n in networks)
