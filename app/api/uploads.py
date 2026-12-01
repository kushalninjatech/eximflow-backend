"""Reading multipart uploads with a size cap, so an oversized file is refused while it streams
instead of after it has been read whole."""

from __future__ import annotations

from fastapi import UploadFile

from app.core import copy
from app.core.exceptions import PayloadTooLargeError

CHUNK = 1024 * 1024


async def read_capped(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := await file.read(CHUNK):
        size += len(chunk)
        if size > max_bytes:
            raise PayloadTooLargeError(
                copy.DOCUMENTS["too_large"].format(limit_mb=max_bytes // 2**20),
                context={"limit": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)
