"""No scanning: every file passes. The default until a real engine is configured (ADR 0030)."""

from __future__ import annotations

from app.clients.scanning.base import ScanResult


class NoopScanner:
    async def scan(self, data: bytes, filename: str) -> ScanResult:
        return ScanResult(clean=True)
