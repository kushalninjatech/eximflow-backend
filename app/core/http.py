"""HTTP concurrency helpers: weak ETags over a row `version`, and `If-Match` checks."""

from __future__ import annotations

import re

from app.core.exceptions import PreconditionFailedError, PreconditionRequiredError

_ETAG = re.compile(r'^(?:W/)?"(\d+)"$')


def etag_for(version: int) -> str:
    return f'W/"{version}"'


def parse_if_match(header: str | None) -> int:
    """The version a client last saw. Writes to versioned resources must send it."""
    if header is None or not header.strip():
        raise PreconditionRequiredError("Send the If-Match header from your last read.")
    match = _ETAG.match(header.strip())
    if match is None:
        raise PreconditionFailedError("If-Match must be an ETag returned by this API.")
    return int(match.group(1))


def ensure_version(expected: int, actual: int) -> None:
    if expected != actual:
        raise PreconditionFailedError(
            "Someone changed this record after you loaded it. Reload and try again.",
            details={"current_version": actual},
        )
