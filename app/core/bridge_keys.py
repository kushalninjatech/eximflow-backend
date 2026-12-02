"""Tally bridge API keys (ADR 0115): format, generation, hashing, parsing. Pure.

A key is `eftb_<key_id>.<secret>`:

- `key_id`: 16 lowercase base32 characters (80 random bits). Public: it is shown in lists and
  logs and is how the API finds the key (and its workspace) before anything else is known.
- `secret`: 43 base64url characters (256 random bits). Shown once, never stored: the database
  keeps the SHA-256 of the whole token. A slow password hash buys nothing for 256 random bits, and
  comparing hashes with `hmac.compare_digest` keeps the check constant-time.

The `eftb_` prefix lets secret scanners recognise a leaked key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

from app.core.tally_constants import BRIDGE_KEY_PREFIX

_KEY = re.compile(r"^eftb_(?P<key_id>[a-z2-7]{16})\.(?P<secret>[A-Za-z0-9_-]{43})$")


@dataclass(frozen=True)
class NewBridgeKey:
    key_id: str
    token: str  # the whole key, shown to the person once
    secret_hash: str

    @property
    def hint(self) -> str:
        """What lists show: the prefix and the public id, never the secret."""
        return f"{BRIDGE_KEY_PREFIX}{self.key_id}"


@dataclass(frozen=True)
class ParsedBridgeKey:
    key_id: str
    token: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def generate() -> NewBridgeKey:
    key_id = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()
    secret = secrets.token_urlsafe(32)
    token = f"{BRIDGE_KEY_PREFIX}{key_id}.{secret}"
    return NewBridgeKey(key_id=key_id, token=token, secret_hash=hash_token(token))


def parse(token: str) -> ParsedBridgeKey | None:
    """The key's parts, or None when it can't be a bridge key (no lookup is made then)."""
    match = _KEY.fullmatch(token.strip())
    if match is None:
        return None
    return ParsedBridgeKey(key_id=match.group("key_id"), token=match.group(0))


def matches(token: str, secret_hash: str) -> bool:
    return hmac.compare_digest(hash_token(token), secret_hash)


def looks_like_bridge_key(token: str) -> bool:
    return token.strip().startswith(BRIDGE_KEY_PREFIX)
