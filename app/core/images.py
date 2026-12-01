"""Brand and signature images (ADR 0078): type from the first bytes, dimensions from the header.

Pure and dependency-free: PNG's IHDR chunk and JPEG's start-of-frame marker carry the size, so no
image library touches untrusted bytes in the request path.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from app.core.files import JPEG, PNG, sniff_mime

_PNG_IHDR = b"IHDR"
# JPEG start-of-frame markers (C0-CF except DHT C4, JPG C8 and DAC CC).
_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_STANDALONE = frozenset({0x01, *range(0xD0, 0xD8)})


@dataclass(frozen=True, slots=True)
class ImageInfo:
    mime_type: str
    width: int
    height: int


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[12:16] != _PNG_IHDR:
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in _STANDALONE:
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if length < 2:
            return None
        if marker in _SOF:
            if i + 9 > n:
                return None
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        if marker == 0xDA:  # start of scan before any frame header
            return None
        i += 2 + length
    return None


def image_info(data: bytes) -> ImageInfo | None:
    """PNG or JPEG with a readable size, else None."""
    mime = sniff_mime(data)
    size: tuple[int, int] | None = None
    if mime == PNG:
        size = _png_size(data)
    elif mime == JPEG:
        size = _jpeg_size(data)
    if mime is None or size is None or size[0] <= 0 or size[1] <= 0:
        return None
    return ImageInfo(mime, size[0], size[1])


@dataclass(frozen=True, slots=True)
class ImageRules:
    max_bytes: int
    min_side: int = 16
    max_side: int = 6000


def check_image(data: bytes, rules: ImageRules) -> ImageInfo | str:
    """The image, or the copy key of why it is refused (`too_large`, `not_image`, `size`)."""
    if len(data) > rules.max_bytes:
        return "too_large"
    info = image_info(data)
    if info is None:
        return "not_image"
    if (
        min(info.width, info.height) < rules.min_side
        or max(info.width, info.height) > rules.max_side
    ):
        return "size"
    return info
