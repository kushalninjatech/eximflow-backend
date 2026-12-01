"""Virus-scan hook for uploads (ADR 0030). The default does nothing; a real engine (ClamAV, a
cloud scanner) plugs in behind this interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ScanResult:
    clean: bool
    signature: str | None = None  # what was found; for logs, never shown to users


class VirusScanner(Protocol):
    async def scan(self, data: bytes, filename: str) -> ScanResult: ...
