"""Virus scanner factory — picks the implementation from `VIRUS_SCANNER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.scanning.base import VirusScanner
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_virus_scanner() -> VirusScanner:
    settings = get_settings()
    match settings.virus_scanner:
        case "none":
            from app.clients.scanning.noop import NoopScanner

            return NoopScanner()
        case "fake" if settings.allows_fakes:
            from app.clients.scanning.fake import FakeScanner

            return FakeScanner()
    raise ConfigError(f"Unsupported virus scanner: {settings.virus_scanner!r}")
