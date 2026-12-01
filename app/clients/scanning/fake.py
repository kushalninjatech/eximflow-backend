"""Test scanner: rejects any file containing `MARKER`, passes everything else."""

from __future__ import annotations

from app.clients.scanning.base import ScanResult

MARKER = b"EXIMFLOW-TEST-MALWARE-MARKER"
SIGNATURE = "Eximflow.Test.Marker"


class FakeScanner:
    def __init__(self) -> None:
        self.scanned: list[str] = []

    async def scan(self, data: bytes, filename: str) -> ScanResult:
        self.scanned.append(filename)
        if MARKER in data:
            return ScanResult(clean=False, signature=SIGNATURE)
        return ScanResult(clean=True)
