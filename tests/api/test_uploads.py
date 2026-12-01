"""Uploads are cut off as soon as they pass the size limit."""

from __future__ import annotations

import io

import pytest
from fastapi import UploadFile

from app.api.uploads import CHUNK, read_capped
from app.core.exceptions import PayloadTooLargeError


async def test_reads_within_the_limit() -> None:
    data = b"x" * (CHUNK + 10)
    assert await read_capped(UploadFile(io.BytesIO(data)), len(data)) == data


async def test_stops_past_the_limit() -> None:
    with pytest.raises(PayloadTooLargeError):
        await read_capped(UploadFile(io.BytesIO(b"x" * (CHUNK * 3))), CHUNK + 1)
