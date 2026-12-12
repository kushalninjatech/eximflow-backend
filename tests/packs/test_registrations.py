"""Registration types from country packs (ADR 0078)."""

from __future__ import annotations

import pytest

from app.packs.base import OTHER_REGISTRATION
from app.packs.registry import PACKS, get_pack
from app.validators.codes import ValidationCode
from tests.access_support import AD_CODE, DE_EORI, DE_VAT, GSTIN, IEC


def codes(country: str) -> list[str]:
    return [t.code for t in get_pack(country).registration_types()]


def test_india_lists_its_registrations_then_tax_ids_then_other() -> None:
    assert codes("IN") == ["AD_CODE", "LUT", "RCMC", "AEO", "REX", "GSTIN", "IEC", "PAN", "OTHER"]


def test_a_non_indian_pack_offers_its_tax_ids() -> None:
    # Registrations (EU tickets add AEO, REX, BTI, CBAM_DECLARANT) come first, then tax ids, then OTHER.
    assert codes("DE")[-3:] == ["VAT", "EORI", "OTHER"]
    assert codes("ZZ") == ["OTHER"]


@pytest.mark.parametrize("pack", list(PACKS.values()), ids=lambda p: p.code)
def test_every_pack_ends_with_other_and_has_unique_codes(pack: object) -> None:
    types = pack.registration_types()  # type: ignore[attr-defined]
    assert types[-1] is OTHER_REGISTRATION
    assert len({t.code for t in types}) == len(types)


@pytest.mark.parametrize(
    ("country", "kind", "raw", "value"),
    [
        ("IN", "GSTIN", GSTIN.lower(), GSTIN),
        ("IN", "IEC", IEC, IEC),
        ("IN", "AD_CODE", "0123456 7890123", AD_CODE),
        ("IN", "LUT", "ad270319000123a", "AD270319000123A"),
        ("IN", "RCMC", "  PLEXCIL / 2026 / 0042 ", "PLEXCIL / 2026 / 0042"),
        ("DE", "VAT", "DE 987 654 328", DE_VAT),
        ("DE", "EORI", DE_EORI, DE_EORI),
        ("ZZ", "other", "Licence 77", "Licence 77"),
    ],
)
def test_valid_numbers_are_normalised(country: str, kind: str, raw: str, value: str) -> None:
    result = get_pack(country).validate_registration(kind, raw)
    assert result.ok, result.message
    assert result.value == value


@pytest.mark.parametrize(
    ("country", "kind", "raw", "code"),
    [
        ("IN", "GSTIN", "27AAPFU0939F1ZX", ValidationCode.TAX_ID_CHECKSUM),
        ("IN", "AD_CODE", "1234", ValidationCode.TAX_ID_FORMAT),
        ("IN", "LUT", "12345", ValidationCode.TAX_ID_FORMAT),
        ("IN", "RCMC", "   ", ValidationCode.REQUIRED),
        ("IN", "VAT", "DE987654328", ValidationCode.REGISTRATION_TYPE_UNKNOWN),
        ("DE", "GSTIN", GSTIN, ValidationCode.REGISTRATION_TYPE_UNKNOWN),
        ("DE", "VAT", "DE987654321", ValidationCode.TAX_ID_CHECKSUM),
        ("ZZ", "OTHER", "x" * 65, ValidationCode.TAX_ID_FORMAT),
    ],
)
def test_invalid_numbers_are_refused(country: str, kind: str, raw: str, code: str) -> None:
    result = get_pack(country).validate_registration(kind, raw)
    assert not result.ok
    assert result.code == code
    assert result.message


def test_expiry_and_multiplicity_flags() -> None:
    pack = get_pack("IN")
    lut, ad, iec, gstin = (pack.registration_type(k) for k in ("LUT", "AD_CODE", "IEC", "GSTIN"))
    assert lut is not None
    assert lut.expires
    assert not lut.multiple
    assert ad is not None
    assert ad.multiple
    assert not ad.on_trade_documents
    assert iec is not None
    assert iec.on_trade_documents
    assert not iec.expires
    assert gstin is not None
    assert gstin.on_trade_documents
