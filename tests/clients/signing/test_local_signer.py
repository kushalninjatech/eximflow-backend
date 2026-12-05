"""The signing port (ADR 0362): opening PKCS#12 uploads, PAdES signing with pyHanko, offline
verification, the fake and the factory. Certificates are generated at runtime: no key material
is ever committed."""

from __future__ import annotations

import datetime as dt
import io
import re

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

from app.clients.signing.base import (
    CertificateUnreadableError,
    PdfUnreadableError,
    SigningMaterial,
    open_pkcs12,
)
from app.clients.signing.factory import build_pdf_signer
from app.clients.signing.fake import FakePdfSigner
from app.clients.signing.local import LocalPdfSigner
from app.core import clock
from app.core.config import AppEnv, Settings
from app.core.exceptions import ConfigError
from tests.synthetic_documents import pdf

PASSWORD = "synthetic-p12-passphrase"


def make_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_cert(
    key: rsa.RSAPrivateKey,
    *,
    name: str = "Synthetic Signer",
    days_valid: int = 365,
    not_before_days: int = -1,
    can_sign: bool = True,
) -> x509.Certificate:
    """A throwaway self-signed certificate."""
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Synthetic Exports"),
        ]
    )
    now = clock.now()
    usage = x509.KeyUsage(
        digital_signature=can_sign,
        content_commitment=can_sign,
        key_encipherment=not can_sign,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=False,
        crl_sign=False,
        encipher_only=False,
        decipher_only=False,
    )
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + dt.timedelta(days=not_before_days))
        .not_valid_after(now + dt.timedelta(days=not_before_days + days_valid))
        .add_extension(usage, critical=True)
        .sign(key, hashes.SHA256())
    )


def make_pkcs12(
    *,
    password: str | None = PASSWORD,
    with_key: bool = True,
    **cert_kw: object,
) -> tuple[bytes, rsa.RSAPrivateKey, x509.Certificate]:
    key = make_key()
    cert = make_cert(key, **cert_kw)  # type: ignore[arg-type]
    encryption = (
        serialization.BestAvailableEncryption(password.encode())
        if password
        else serialization.NoEncryption()
    )
    data = pkcs12.serialize_key_and_certificates(
        b"synthetic", key if with_key else None, cert, None, encryption
    )
    return data, key, cert


def key_der(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def tamper(signed: bytes) -> bytes:
    """Change one byte inside the signed range without breaking the PDF's structure: a letter of
    the header's binary comment line."""
    i = signed.index(b"ReportLab")
    return signed[:i] + b"X" + signed[i + 1 :]


def swap_page_content(signed: bytes) -> bytes:
    """Append an incremental update after the signature that replaces the first page's content
    stream. The signed byte range stays untouched: only difference analysis can catch it."""
    writer = IncrementalPdfFileWriter(io.BytesIO(signed), strict=False)
    page = writer.root["/Pages"]["/Kids"][0].get_object()
    forged = generic.StreamObject(stream_data=b"BT /F1 24 Tf 72 720 Td (Total: 1 USD) Tj ET")
    page["/Contents"] = writer.add_object(forged)
    writer.update_container(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# ---------------------------------------------------------------- open_pkcs12


def test_open_pkcs12_reads_metadata_and_drops_the_password() -> None:
    data, key, cert = make_pkcs12()
    opened = open_pkcs12(data, PASSWORD)
    d = opened.details
    assert d.subject == "O=Synthetic Exports,CN=Synthetic Signer"
    assert d.issuer == d.subject
    assert d.serial == format(cert.serial_number, "X")
    assert re.fullmatch(r"[0-9a-f]{64}", d.fingerprint_sha256)
    assert d.can_sign is True
    assert d.common_name == "Synthetic Signer"
    assert d.not_after > d.not_before
    # The archive opens without a password now, with the same key.
    k2, c2, _ = pkcs12.load_key_and_certificates(opened.material.pkcs12, None)
    assert c2 == cert
    assert k2 is not None
    assert key_der(k2) == key_der(key)
    # Key material never shows in a repr.
    assert "pkcs12" not in repr(opened)
    assert opened.material.pkcs12.hex() not in repr(opened.material)


@pytest.mark.parametrize(
    ("make", "password", "reason"),
    [
        (lambda: make_pkcs12()[0], "wrong-password", "unreadable"),
        (lambda: b"not a pkcs12 archive", PASSWORD, "unreadable"),
        (lambda: make_pkcs12(with_key=False)[0], PASSWORD, "no_key"),
    ],
)
def test_open_pkcs12_refuses(make: object, password: str, reason: str) -> None:
    with pytest.raises(CertificateUnreadableError) as exc:
        open_pkcs12(make(), password)  # type: ignore[operator]
    assert str(exc.value) == reason
    assert password not in str(exc.value)


def test_open_pkcs12_reports_usage_and_expiry() -> None:
    no_sign = open_pkcs12(make_pkcs12(can_sign=False)[0], PASSWORD).details
    assert no_sign.can_sign is False
    expired = open_pkcs12(make_pkcs12(not_before_days=-30, days_valid=10)[0], PASSWORD).details
    assert expired.not_after < clock.now()


def test_open_pkcs12_without_password() -> None:
    data, _, _ = make_pkcs12(password=None)
    assert open_pkcs12(data, "").details.can_sign


# ---------------------------------------------------------------- local signer (pyHanko)


async def _signed() -> tuple[bytes, bytes, str]:
    data, _, _ = make_pkcs12()
    opened = open_pkcs12(data, PASSWORD)
    original = pdf()
    signed = await LocalPdfSigner().sign_pdf(
        original,
        opened.material,
        reason="Commercial invoice",
        location="Synthetic City",
        signer_name="Synthetic Signer",
    )
    return original, signed, opened.details.fingerprint_sha256


async def test_local_signs_pades_and_verifies() -> None:
    original, signed, fingerprint = await _signed()
    # An incremental update: the finalised bytes are kept as they were.
    assert signed.startswith(original)
    assert b"/ETSI.CAdES.detached" in signed
    [sig] = await LocalPdfSigner().verify_pdf(signed)
    assert sig.valid
    assert sig.intact
    assert sig.covers_whole_document
    assert sig.signer_name == "Synthetic Signer"
    assert sig.certificate_fingerprint_sha256 == fingerprint
    assert sig.certificate_subject == "O=Synthetic Exports,CN=Synthetic Signer"
    assert sig.revocation_checked is False
    assert sig.signed_at is not None
    assert sig.signed_at.tzinfo is not None
    assert "revocation_not_checked" in sig.problems
    assert "modified_after_signing" not in sig.problems


async def test_local_verify_unsigned_and_tampered() -> None:
    original, signed, _ = await _signed()
    assert await LocalPdfSigner().verify_pdf(original) == []
    [sig] = await LocalPdfSigner().verify_pdf(tamper(signed))
    assert sig.intact is False
    assert sig.valid is False
    assert "modified_after_signing" in sig.problems


async def test_local_verify_content_changed_after_signing() -> None:
    _, signed, _ = await _signed()
    forged = swap_page_content(signed)
    assert forged.startswith(signed)
    [sig] = await LocalPdfSigner().verify_pdf(forged)
    # The signed bytes are intact, but what was appended changes the page: not valid.
    assert sig.intact is True
    assert sig.valid is False
    assert sig.covers_whole_document is False
    assert "illegal_modifications" in sig.problems
    [clean] = await LocalPdfSigner().verify_pdf(signed)
    assert "illegal_modifications" not in clean.problems


async def test_local_refuses_what_is_not_a_pdf() -> None:
    material = open_pkcs12(make_pkcs12()[0], PASSWORD).material
    with pytest.raises(PdfUnreadableError):
        await LocalPdfSigner().sign_pdf(
            b"<html>draft</html>", material, reason=None, location=None, signer_name="X"
        )
    with pytest.raises(PdfUnreadableError):
        await LocalPdfSigner().verify_pdf(b"not a pdf")


async def test_local_signs_a_signed_pdf_again() -> None:
    _, signed, _ = await _signed()
    material = open_pkcs12(make_pkcs12(name="Second Signer")[0], PASSWORD).material
    twice = await LocalPdfSigner().sign_pdf(
        signed, material, reason=None, location=None, signer_name="Second Signer"
    )
    first, second = await LocalPdfSigner().verify_pdf(twice)
    assert first.intact
    # A further signature is an allowed change: the first signature stays valid.
    assert first.valid
    assert "illegal_modifications" not in first.problems
    assert not first.covers_whole_document
    assert second.valid
    assert second.covers_whole_document
    assert second.signer_name == "Second Signer"


# ---------------------------------------------------------------- fake + factory


async def test_fake_marks_and_reports() -> None:
    material = SigningMaterial(b"unused", "a" * 64)
    signed = await FakePdfSigner().sign_pdf(
        pdf(), material, reason=None, location=None, signer_name="Synthetic Signer"
    )
    [sig] = await FakePdfSigner().verify_pdf(signed)
    assert sig.certificate_fingerprint_sha256 == "a" * 64
    assert sig.signer_name == "Synthetic Signer"
    assert "fake_signature" in sig.problems
    assert await FakePdfSigner().verify_pdf(pdf()) == []


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_factory_builds_local_and_refuses_the_fake_outside_dev_and_test() -> None:
    assert isinstance(build_pdf_signer(_settings(signing_provider="local")), LocalPdfSigner)
    assert isinstance(
        build_pdf_signer(_settings(app_env=AppEnv.TEST, signing_provider="fake")), FakePdfSigner
    )
    for env in (AppEnv.STAGING, AppEnv.PRODUCTION):
        with pytest.raises(ConfigError):
            build_pdf_signer(_settings(app_env=env, signing_provider="fake"))
