"""Cursor-paginated list response, shared by every list endpoint."""

from __future__ import annotations

from pydantic import BaseModel


class Page[T](BaseModel):
    items: list[T]
    # Opaque; pass back as `?cursor=` for the next page. None on the last page.
    next_cursor: str | None = None
