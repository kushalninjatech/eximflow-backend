"""#331 signing (ADR 0362)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

SIGNING: Final[dict[str, str]] = {
    "certificate_invalid": (
        "This certificate file can't be used. Check the file and its password: it must be a "
        "PKCS#12 (.p12 or .pfx) file with a private key that is allowed to sign."
    ),
    "certificate_not_yet_valid": "This certificate is not valid until {date}.",
    "certificate_expired": (
        "This certificate expired on {date}. Upload a current one to sign documents."
    ),
    "certificate_empty": "Choose a certificate file to upload.",
    "signatory_not_found": "There is no such signatory in the company settings.",
    "no_certificate": (
        "This signatory has no signing certificate. Upload one in the company settings."
    ),
    "not_signatory": "Only {name} or an owner can sign with this signatory's certificate.",
    "sign_requires_final": "Only a finalised PDF can be signed.",
    "certificate_unavailable": (
        "The signing certificate could not be opened. Upload it again to sign documents."
    ),
    "pdf_unreadable": "This document's file could not be read as a PDF.",
    "signing_failed": "This PDF could not be signed.",
    "uploaded": "Uploaded a signing certificate for {name}",
    "removed": "Removed the signing certificate of {name}",
    "signed": "Signed by {name}",
    "signed_reason": "Signed by {name} when it was finalised",
}
