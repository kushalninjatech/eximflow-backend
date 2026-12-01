"""Validated image uploads for the company brand and member signatures (ADR 0078).

The type and size come from the bytes (never the file name or Content-Type), the virus scanner
sees every file, and objects are stored under the tenant's root with a fresh key.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core import copy
from app.core.exceptions import (
    FileRejectedError,
    PayloadTooLargeError,
    UnprocessableError,
    UnsupportedMediaTypeError,
)
from app.core.files import JPEG
from app.core.images import ImageInfo, ImageRules, check_image, image_info
from app.core.tenancy import TenantContext

SIGNED_URL_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class StoredImage:
    key: str
    info: ImageInfo


def _extension(mime: str) -> str:
    return ".jpg" if mime == JPEG else ".png"


async def store_image(
    ctx: TenantContext,
    storage: ObjectStorage,
    scanner: VirusScanner,
    data: bytes,
    *,
    rules: ImageRules,
    prefix: str,
) -> StoredImage:
    checked = check_image(data, rules)
    if checked == "too_large":
        raise PayloadTooLargeError(
            copy.COMPANY["image_too_large"].format(limit_kb=rules.max_bytes // 1024),
            context={"limit": rules.max_bytes},
        )
    if checked == "not_image":
        raise UnsupportedMediaTypeError(copy.COMPANY["image_not_image"])
    if checked == "size":
        raise UnprocessableError(
            copy.COMPANY["image_size"].format(min=rules.min_side, max=rules.max_side),
            details={"code": "image_size"},
        )
    assert isinstance(checked, ImageInfo)
    scan = await scanner.scan(data, f"{prefix}{_extension(checked.mime_type)}")
    if not scan.clean:
        raise FileRejectedError(copy.COMPANY["image_rejected"])
    key = f"{prefix}-{uuid.uuid4().hex}{_extension(checked.mime_type)}"
    await storage.put(ctx, key, data, checked.mime_type)
    return StoredImage(key, checked)


async def load_image(
    ctx: TenantContext, storage: ObjectStorage, key: str | None
) -> tuple[bytes, ImageInfo] | None:
    """The stored image and its header facts, or None when there is none or it can't be read."""
    if key is None:
        return None
    try:
        data = await storage.get(ctx, key)
    except Exception:  # noqa: BLE001 - a missing object prints without the image, never fails
        return None
    info = image_info(data)
    return (data, info) if info is not None else None
