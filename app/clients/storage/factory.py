"""Object storage factory — picks the implementation from `STORAGE_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_storage() -> ObjectStorage:
    settings = get_settings()
    match settings.storage_provider:
        case "s3":
            from app.clients.storage.s3 import S3Storage

            return S3Storage(settings)
        case "fake" if settings.allows_fakes:
            from app.clients.storage.fake import FakeStorage

            return FakeStorage()
    raise ConfigError(f"Unsupported storage provider: {settings.storage_provider!r}")
