"""Fake signer (development/test only; the factory refuses it elsewhere, ADR 0362).

Signs nothing: it appends a PDF comment line naming the certificate, and `verify_pdf` reports one
"valid" signature per marker line. Never a real signature, never a trust decision.
"""

from __future__ import annotations

import re

from app.clients.signing.base import PdfUnreadableError, SignatureInfo, SigningMaterial

MARKER = b"%EXIMFLOW-FAKE-SIGNATURE"
_LINE = re.compile(rb"%EXIMFLOW-FAKE-SIGNATURE ([0-9a-f]{64}) ([^\r\n]*)")


class FakePdfSigner:
    async def sign_pdf(
        self,
        pdf: bytes,
        cert: SigningMaterial,
        *,
        reason: str | None,
        location: str | None,
        signer_name: str,
    ) -> bytes:
        if not pdf.startswith(b"%PDF-"):
            raise PdfUnreadableError("unreadable_pdf")
        name = signer_name.encode("ascii", "replace")[:120]
        return pdf + b"\n" + MARKER + b" " + cert.fingerprint_sha256.encode() + b" " + name + b"\n"

    async def verify_pdf(self, pdf: bytes) -> list[SignatureInfo]:
        if not pdf.startswith(b"%PDF-"):
            raise PdfUnreadableError("unreadable_pdf")
        return [
            SignatureInfo(
                field_name=f"FakeSignature{i}",
                signer_name=m.group(2).decode("ascii", "replace") or None,
                signed_at=None,
                valid=True,
                intact=True,
                covers_whole_document=True,
                certificate_subject=None,
                certificate_fingerprint_sha256=m.group(1).decode(),
                revocation_checked=False,
                problems=["fake_signature"],
            )
            for i, m in enumerate(_LINE.finditer(pdf), start=1)
        ]
