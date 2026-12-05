"""Digital signature port: sign a finalised PDF with a signatory's certificate (PAdES baseline-B)
and report the signatures a PDF carries (ADR 0362). Vendor-free.

`local` signs in process with pyHanko; `fake` (development/test only) marks the file and reports
fake results. Cloud signing services and remote HSMs (E11) implement the same `PdfSigner`.

`open_pkcs12` is the one place an uploaded PKCS#12 archive is opened. It uses `cryptography`
(already the field-encryption dependency, not a signing vendor) and hands back the archive
re-serialised WITHOUT its password, ready to be sealed by field encryption: the upload password
is used once, here, and never kept.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa
from cryptography.hazmat.primitives.serialization import pkcs12

# Signing keys pyHanko can sign PAdES with.
_SIGNING_KEYS = (
    rsa.RSAPrivateKey,
    ec.EllipticCurvePrivateKey,
    ed25519.Ed25519PrivateKey,
    ed448.Ed448PrivateKey,
)


@dataclass(frozen=True)
class SigningMaterial:
    """A signatory's key and certificate chain, in memory only while a document is signed.

    `pkcs12` is an unencrypted PKCS#12 archive: it exists only after field encryption opened the
    stored copy, and is never logged (`repr=False`)."""

    pkcs12: bytes = field(repr=False)
    fingerprint_sha256: str


@dataclass(frozen=True)
class CertificateDetails:
    """Public facts about a signing certificate; safe to store, show and log."""

    subject: str
    issuer: str
    serial: str
    not_before: datetime
    not_after: datetime
    fingerprint_sha256: str
    # The key usage extension allows signing (digitalSignature or nonRepudiation), or is absent.
    can_sign: bool
    # The signer's common name, for the signature dictionary's /Name.
    common_name: str | None


@dataclass(frozen=True)
class OpenedCertificate:
    details: CertificateDetails
    material: SigningMaterial = field(repr=False)


@dataclass(frozen=True)
class SignatureInfo:
    """One signature found in a PDF, as the validator saw it."""

    field_name: str
    signer_name: str | None
    signed_at: datetime | None
    # Intact, cryptographically sound and made while the certificate was valid.
    valid: bool
    # The signed bytes are unchanged.
    intact: bool
    covers_whole_document: bool
    certificate_subject: str | None
    certificate_fingerprint_sha256: str | None
    # Revocation (OCSP/CRL) is never fetched: validation runs offline.
    revocation_checked: bool
    problems: list[str]


class CertificateUnreadableError(Exception):
    """The archive didn't open: unreadable, wrong password, or no private key. The message is a
    fixed reason code, never the library's text (which could echo input)."""


class PdfUnreadableError(Exception):
    """The bytes are not a PDF the signer can read."""


class SigningFailedError(Exception):
    """The signer could not sign this PDF (unsupported structure, encrypted file, bad key)."""


class PdfSigner(Protocol):
    async def sign_pdf(
        self,
        pdf: bytes,
        cert: SigningMaterial,
        *,
        reason: str | None,
        location: str | None,
        signer_name: str,
    ) -> bytes:
        """The PDF with one more signature (an incremental update; earlier bytes unchanged).
        Raises `PdfUnreadableError` / `SigningFailedError`."""
        ...

    async def verify_pdf(self, pdf: bytes) -> list[SignatureInfo]:
        """Every signature in the PDF, in document order ([] when there is none). Raises
        `PdfUnreadableError` when the file can't be parsed."""
        ...


def _key_usage_allows_signing(cert: x509.Certificate) -> bool:
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return True
    return bool(usage.digital_signature or usage.content_commitment)


def common_name(name: x509.Name) -> str | None:
    values = name.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    if not values:
        return None
    value = values[0].value
    return value if isinstance(value, str) else value.decode(errors="replace")


def certificate_details(cert: x509.Certificate) -> CertificateDetails:
    der = cert.public_bytes(serialization.Encoding.DER)
    return CertificateDetails(
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
        serial=format(cert.serial_number, "X")[:80],
        not_before=cert.not_valid_before_utc.astimezone(UTC),
        not_after=cert.not_valid_after_utc.astimezone(UTC),
        fingerprint_sha256=hashlib.sha256(der).hexdigest(),
        can_sign=_key_usage_allows_signing(cert),
        common_name=common_name(cert.subject),
    )


def open_pkcs12(data: bytes, password: str | None) -> OpenedCertificate:
    """Open an uploaded PKCS#12 archive with its password and re-serialise it without one.

    Raises `CertificateUnreadableError` with a reason code: `unreadable` (not PKCS#12, or the
    password is wrong; the format can't tell the two apart), `no_key`, `no_certificate`,
    `unsupported_key`."""
    secret = password.encode() if password else None
    try:
        key, cert, extra = pkcs12.load_key_and_certificates(data, secret)
    except Exception:  # noqa: BLE001 - any parse failure is the same answer; never echo it
        raise CertificateUnreadableError("unreadable") from None
    if key is None:
        raise CertificateUnreadableError("no_key")
    if cert is None:
        raise CertificateUnreadableError("no_certificate")
    if not isinstance(key, _SIGNING_KEYS):
        raise CertificateUnreadableError("unsupported_key")
    details = certificate_details(cert)
    archive = pkcs12.serialize_key_and_certificates(
        None, key, cert, list(extra) or None, serialization.NoEncryption()
    )
    return OpenedCertificate(details, SigningMaterial(archive, details.fingerprint_sha256))
