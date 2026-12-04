"""Virus-scan hook for uploads (ADR 0030). The default does nothing; a real engine plugs in behind
this interface: ClamAV's daemon with `VIRUS_SCANNER=clamav` (ADR 0431)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ScanResult:
    clean: bool
    signature: str | None = None  # what was found; for logs, never shown to users


class VirusScanner(Protocol):
    async def scan(self, data: bytes, filename: str) -> ScanResult: ...


class ScannerUnavailableError(Exception):
    """The scanner couldn't give a verdict: unreachable, timed out, or answered with an error (a
    size limit, a broken stream). Uploads fail closed: the file is refused, never stored unscanned,
    and the API answers 503 `scanner_unavailable` (ADR 0431). The message is for logs only."""
