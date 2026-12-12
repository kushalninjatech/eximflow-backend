"""Deterministic change detection and quote checks for regulatory watch (#169).

A page changed when the SHA-256 of its bytes differs from the last stored copy. What changed is a
line diff of the pages' text (`app.clients.web_fetch.text.page_text`). A model's quote counts only
when it is in the stored page's text verbatim; whitespace runs count as one space (pages are
re-flowed by text extraction), nothing else is forgiven."""

from __future__ import annotations

import difflib
import hashlib
import re

MAX_DIFF_LINES = 400
_SPACES = re.compile(r"\s+")


def content_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def changed_lines(before: str, after: str, *, limit: int = MAX_DIFF_LINES) -> list[str]:
    """Lines added (`+ `) and removed (`- `) from `before` to `after`, in page order."""
    out: list[str] = []
    for line in difflib.ndiff(before.splitlines(), after.splitlines()):
        if line.startswith(("+ ", "- ")):
            out.append(line)
            if len(out) >= limit:
                break
    return out


def _flat(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def quote_in(quote: str, text: str) -> bool:
    """Is `quote` in `text` verbatim (whitespace runs as one space)? An empty quote never is."""
    q = _flat(quote)
    return bool(q) and q in _flat(text)
