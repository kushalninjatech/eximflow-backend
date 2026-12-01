"""Synthetic images and bank details for the access and company tests (no real data)."""

from __future__ import annotations

import io

from PIL import Image


def png(width: int = 200, height: int = 80, color: tuple[int, int, int] = (20, 60, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def jpeg(width: int = 300, height: int = 120) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 200, 200)).save(buf, format="JPEG")
    return buf.getvalue()


# Synthetic, checksum-valid identifiers (ISO 13616 example IBAN; public test BICs).
DE_IBAN = "DE89370400440532013000"
DE_BIC = "COBADEFFXXX"
IN_ACCOUNT = "123456789012"
IN_SWIFT = "HDFCINBBXXX"
IN_IFSC = "HDFC0000123"
# GSTIN of the format examples (state 27, synthetic PAN); IEC = that PAN.
GSTIN = "27AAPFU0939F1ZV"
IEC = "AAPFU0939F"
AD_CODE = "01234567890123"
# Synthetic German VAT number with a valid check digit; synthetic EORI.
DE_VAT = "DE987654328"
DE_EORI = "DE1234567890123"
