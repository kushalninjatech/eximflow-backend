"""Virus scanner factory — picks the implementation from `VIRUS_SCANNER` (none | fake | clamav).
One per process."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import TYPE_CHECKING

from app.clients.scanning.base import VirusScanner
from app.core.config import Settings, get_settings
from app.core.constants import DependencyName
from app.core.exceptions import ConfigError

if TYPE_CHECKING:
    from app.clients.scanning.clamav import ClamAVScanner

# Every setting that caps an uploaded file. CLAMAV_MAX_BYTES must cover the largest (ADR 0431).
UPLOAD_LIMIT_SETTINGS = (
    "document_max_bytes",
    "brand_logo_max_bytes",
    "brand_letterhead_max_bytes",
    "signature_max_bytes",
    "compose_logo_max_bytes",
    "import_max_bytes",
    "statement_max_bytes",
)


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
        case "clamav":
            return get_clamav_scanner()
    raise ConfigError(f"Unsupported virus scanner: {settings.virus_scanner!r}")


def largest_upload_bytes(settings: Settings) -> tuple[str, int]:
    """The upload limit setting with the highest value, and that value."""
    limits = {name: int(getattr(settings, name)) for name in UPLOAD_LIMIT_SETTINGS}
    name = max(limits, key=limits.__getitem__)
    return name, limits[name]


@lru_cache
def get_clamav_scanner() -> ClamAVScanner:
    """clamd over TCP (ADR 0431). Refuses to build when CLAMAV_MAX_BYTES is below an upload limit:
    a file the API accepts must never be too large to scan."""
    from app.clients.scanning.clamav import ClamAVScanner

    settings = get_settings()
    limit_name, limit = largest_upload_bytes(settings)
    if settings.clamav_max_bytes < limit:
        raise ConfigError(
            f"CLAMAV_MAX_BYTES ({settings.clamav_max_bytes}) is smaller than "
            f"{limit_name.upper()} ({limit}): every accepted upload must fit in one scan"
        )
    return ClamAVScanner(
        settings.clamav_host,
        settings.clamav_port,
        timeout_s=settings.clamav_timeout_s,
        max_bytes=settings.clamav_max_bytes,
    )


def virus_scanner_checks() -> dict[DependencyName, Callable[[], Awaitable[object]]]:
    """Readiness checks for the configured scanner: clamd answers `PING` with `PONG` when
    `VIRUS_SCANNER=clamav`; the other scanners have nothing to reach."""
    if get_settings().virus_scanner != "clamav":
        return {}

    async def ping_clamd() -> None:
        await get_clamav_scanner().ping()

    return {DependencyName.CLAMAV: ping_clamd}
