"""In-process PAdES signer (pyHanko 0.38.2, ADR 0362).

Signing: `SimpleSigner.load_pkcs12_data` opens the (password-less, in-memory) archive and
`async_sign_pdf` appends an invisible approval signature with SubFilter `ETSI.CAdES.detached`
(PAdES baseline-B: no timestamp, no embedded revocation data) as an incremental update, so the
finalised bytes stay byte-for-byte inside the signed file.

Verification runs offline: no trust list is configured and nothing is fetched, so the chain of
trust and revocation are reported as not checked (`revocation_checked: false`, problem
`chain_not_verified`). What is judged here: the signed bytes are unchanged (`intact`), the
signature is cryptographically sound, how much of the file it covers, and whether the signer's
certificate was within its validity period at the claimed signing time, and pyHanko's
difference analysis of any incremental update appended after the signature (only further
signatures and form filling keep a signature valid; problem `illegal_modifications` otherwise).
"""

from __future__ import annotations

import hashlib
import io
import logging
from datetime import UTC, datetime
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import signers
from pyhanko.sign.fields import SigSeedSubFilter
from pyhanko.sign.validation import async_validate_pdf_signature
from pyhanko.sign.validation.settings import KeyUsageConstraints
from pyhanko.sign.validation.status import SignatureCoverageLevel
from pyhanko_certvalidator import ValidationContext

from app.clients.signing.base import (
    PdfUnreadableError,
    SignatureInfo,
    SigningFailedError,
    SigningMaterial,
    common_name,
)

_log = logging.getLogger(__name__)

FIELD_PREFIX = "EximFlowSignature"
# A signer certificate may allow signing through either bit (ETSI EN 319 412-2 prefers
# nonRepudiation for documents; many Class 3 / eIDAS certificates carry both).
_KEY_USAGE = KeyUsageConstraints(
    key_usage={"digital_signature", "non_repudiation"}, match_all_key_usages=False
)


def _x509(cert: Any) -> x509.Certificate | None:
    """pyHanko hands back asn1crypto certificates; read them through `cryptography`."""
    if cert is None:
        return None
    try:
        return x509.load_der_x509_certificate(cert.dump())
    except ValueError:
        return None


def _subject(cert: x509.Certificate | None) -> str | None:
    """RFC 4514, as the certificate store shows it (`base.certificate_details`)."""
    return cert.subject.rfc4514_string() if cert is not None else None


def _fingerprint(cert: x509.Certificate | None) -> str | None:
    if cert is None:
        return None
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def _utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


def _within_validity(cert: x509.Certificate | None, at: datetime | None) -> bool:
    if cert is None or at is None:
        return False
    return cert.not_valid_before_utc <= at <= cert.not_valid_after_utc


class LocalPdfSigner:
    async def sign_pdf(
        self,
        pdf: bytes,
        cert: SigningMaterial,
        *,
        reason: str | None,
        location: str | None,
        signer_name: str,
    ) -> bytes:
        try:
            writer = IncrementalPdfFileWriter(io.BytesIO(pdf), strict=False)
        except Exception:  # noqa: BLE001 - any parse failure is "not a PDF we can sign"
            raise PdfUnreadableError("unreadable_pdf") from None
        try:
            signer = signers.SimpleSigner.load_pkcs12_data(
                cert.pkcs12, other_certs=[], passphrase=None
            )
        except ValueError:
            raise SigningFailedError("key_unreadable") from None
        existing = len(writer.prev.embedded_signatures)
        meta = signers.PdfSignatureMetadata(
            field_name=f"{FIELD_PREFIX}{existing + 1}",
            reason=reason,
            location=location,
            name=signer_name,
            subfilter=SigSeedSubFilter.PADES,
            md_algorithm="sha256",
        )
        try:
            out = await signers.async_sign_pdf(writer, meta, signer=signer)
        except Exception as exc:  # noqa: BLE001 - never echo library text (may hold input)
            _log.warning("pdf signing failed", extra={"error_type": type(exc).__name__})
            raise SigningFailedError("signing_failed") from None
        data: bytes = out.getvalue()
        return data

    async def verify_pdf(self, pdf: bytes) -> list[SignatureInfo]:
        try:
            reader = PdfFileReader(io.BytesIO(pdf), strict=False)
            embedded = list(reader.embedded_signatures)
        except Exception:  # noqa: BLE001
            raise PdfUnreadableError("unreadable_pdf") from None
        return [await self._check(sig) for sig in embedded]

    async def _check(self, sig: Any) -> SignatureInfo:
        name = str(sig.field_name)
        cert: x509.Certificate | None
        try:
            cert = _x509(sig.signer_cert)
        except Exception:  # noqa: BLE001
            cert = None
        claimed: str | None = None
        try:
            raw_name = sig.sig_object.get("/Name")
            claimed = str(raw_name) if raw_name is not None else None
        except Exception:  # noqa: BLE001
            claimed = None
        signer_name = claimed or (common_name(cert.subject) if cert is not None else None)
        try:
            context = ValidationContext(trust_roots=[], allow_fetching=False)
            status = await async_validate_pdf_signature(
                sig, signer_validation_context=context, key_usage_settings=_KEY_USAGE
            )
        except Exception as exc:  # noqa: BLE001 - a broken signature is reported, not raised
            _log.info("signature unreadable", extra={"error_type": type(exc).__name__})
            return SignatureInfo(
                field_name=name,
                signer_name=signer_name,
                signed_at=None,
                valid=False,
                intact=False,
                covers_whole_document=False,
                certificate_subject=_subject(cert),
                certificate_fingerprint_sha256=_fingerprint(cert),
                revocation_checked=False,
                problems=["signature_unreadable"],
            )
        signed_at = _utc(status.signer_reported_dt)
        whole = status.coverage == SignatureCoverageLevel.ENTIRE_FILE
        signing_cert = _x509(status.signing_cert)
        in_period = _within_validity(signing_cert, signed_at)
        # pyHanko's difference analysis of what was appended after the signed revision: another
        # signature or form filling is allowed; anything else (a page's content swapped, objects
        # rewritten) is not, even though the signed byte range itself is untouched.
        allowed_changes = status.docmdp_ok is not False
        problems: list[str] = []
        if not status.intact:
            problems.append("modified_after_signing")
        if not status.valid:
            problems.append("signature_invalid")
        if not whole:
            problems.append("not_whole_document")
        if not allowed_changes:
            problems.append("illegal_modifications")
        if not in_period:
            problems.append("certificate_not_valid_at_signing_time")
        if not status.trusted:
            problems.append("chain_not_verified")
        problems.append("revocation_not_checked")
        return SignatureInfo(
            field_name=name,
            signer_name=signer_name,
            signed_at=signed_at,
            valid=bool(status.intact and status.valid and in_period and allowed_changes),
            intact=bool(status.intact),
            covers_whole_document=whole,
            certificate_subject=_subject(signing_cert),
            certificate_fingerprint_sha256=_fingerprint(signing_cert),
            revocation_checked=False,
            problems=problems,
        )
