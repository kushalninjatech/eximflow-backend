"""Share links (ADR 0391): the token format, generation, hashing and parsing, and the value sets
of a link. Pure.

The API-key design (ADR 0146) with its own prefix: a token is `shl_<key_id>.<secret>`.

- `key_id`: 16 lowercase base32 characters (80 random bits). Public: it is how the public page
  finds the link's workspace (`tenant_for_share_link`) before anything else is known, and it may
  appear in logs.
- `secret`: 43 base64url characters (256 random bits). Shown once, on create, never stored: the
  database keeps the SHA-256 of the whole token. A slow password hash buys nothing against 256
  random bits, and `hmac.compare_digest` keeps the comparison constant-time.
- `hint`: the token's last four characters, so people can tell links apart in a list. Four
  characters of a 256-bit secret leave 232 random bits unknown.

The `shl_` prefix lets secret scanners recognise a leaked link token and keeps it apart from API
keys (`efk_`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final


class ShareSubjectType(StrEnum):
    """What a link shows: a whole shipment, or a chosen set of its documents."""

    SHIPMENT = "shipment"
    DOCUMENT_SET = "document_set"


class ShareLinkStatus(StrEnum):
    """Derived, never stored: `revoked` if revoked; else `pending_approval` until approved; else
    `expired` once `expires_at` has passed; else `active`."""

    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    PENDING_APPROVAL = "pending_approval"


# Every link expires, at most this far ahead of its creation.
MAX_LIFETIME: Final = timedelta(days=90)


def status_of(
    *, revoked_at: datetime | None, approved: bool, expires_at: datetime, now: datetime
) -> ShareLinkStatus:
    if revoked_at is not None:
        return ShareLinkStatus.REVOKED
    if not approved:
        return ShareLinkStatus.PENDING_APPROVAL
    if expires_at <= now:
        return ShareLinkStatus.EXPIRED
    return ShareLinkStatus.ACTIVE


SHARE_TOKEN_PREFIX: Final = "shl_"  # noqa: S105 - a public prefix, not a secret
HINT_LENGTH: Final = 4

_TOKEN = re.compile(r"^shl_(?P<key_id>[a-z2-7]{16})\.(?P<secret>[A-Za-z0-9_-]{43})$")


@dataclass(frozen=True)
class NewShareToken:
    key_id: str
    token: str  # the whole token: returned to the person once, never stored or logged
    secret_hash: str

    @property
    def hint(self) -> str:
        return hint(self.token)


@dataclass(frozen=True)
class ParsedShareToken:
    key_id: str
    token: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def hint(token: str) -> str:
    """What lists show: the token's last four characters."""
    return token[-HINT_LENGTH:]


def generate() -> NewShareToken:
    key_id = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()
    secret = secrets.token_urlsafe(32)
    token = f"{SHARE_TOKEN_PREFIX}{key_id}.{secret}"
    return NewShareToken(key_id=key_id, token=token, secret_hash=hash_token(token))


def parse(token: str) -> ParsedShareToken | None:
    """The token's parts, or None when it can't be a share token (no lookup is made then)."""
    match = _TOKEN.fullmatch(token.strip())
    if match is None:
        return None
    return ParsedShareToken(key_id=match.group("key_id"), token=match.group(0))


def matches(token: str, secret_hash: str) -> bool:
    """Constant-time comparison of the token's hash with the stored one."""
    try:
        digest = hash_token(token)
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(digest, secret_hash)
