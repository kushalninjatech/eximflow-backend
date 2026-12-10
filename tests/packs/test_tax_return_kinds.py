"""Tax return kinds (#864): declaration checks, the IN pack's GSTR-1 kind and its pack-fact key.
Synthetic kinds only."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.core.rules_constants import FactStatus
from app.packs.facts import to_verify
from app.packs.gov_files import GovFileFormat
from app.packs.registry import get_pack, list_packs
from app.packs.tax_returns import (
    TaxReturnField,
    TaxReturnFieldHint,
    TaxReturnHeader,
    TaxReturnKind,
    TaxReturnParsed,
)

SOURCE = "https://example.test/synthetic-return-spec"


def _parse(data: bytes) -> TaxReturnParsed:
    return TaxReturnParsed(header=TaxReturnHeader(tax_id="X", period="2026-01"), lines=())


def _hints() -> tuple[TaxReturnFieldHint, ...]:
    return tuple(
        TaxReturnFieldHint(field=f, refund_error=None, fix="Fix it.") for f in TaxReturnField
    )


def kind(**kw: Any) -> TaxReturnKind:
    values: dict[str, Any] = {
        "code": "SYN_RETURN",
        "name": "Synthetic return",
        "format": GovFileFormat.JSON,
        "tax_id_type": "VAT",
        "refund_programme": "SYN_REFUND",
        "currency": "EUR",
        "tax_tolerance": Decimal("0.5"),
        "parse": _parse,
        "hints": _hints(),
        "provenance": to_verify(SOURCE, what="the portal's format"),
        **kw,
    }
    return TaxReturnKind(**values)


def test_in_declares_gstr1() -> None:
    pack = get_pack("IN")
    gstr1 = pack.tax_return_kind("in_gstr1")
    assert gstr1 is not None
    assert gstr1.code == "IN_GSTR1"
    assert gstr1.format is GovFileFormat.JSON
    assert (gstr1.tax_id_type, gstr1.refund_programme, gstr1.currency) == (
        "GSTIN",
        "IGST_REFUND",
        "INR",
    )
    assert gstr1.tax_tolerance == Decimal("1")
    assert any(p.code == "IGST_REFUND" for p in pack.incentive_programs)
    # Every compared field has exactly one hint; unconfirmed refund codes stay None.
    assert sorted(h.field for h in gstr1.hints) == sorted(TaxReturnField)
    codes = {h.field: h.refund_error for h in gstr1.hints}
    assert codes[TaxReturnField.DECLARATION_NUMBER] == "SB001"
    assert codes[TaxReturnField.INVOICE_NUMBER] == "SB005"
    assert codes[TaxReturnField.TAX_AMOUNT] is None
    assert all("Table 9A" in h.fix for h in gstr1.hints)
    # Provenance: to verify, official sources only.
    assert gstr1.status is FactStatus.TO_VERIFY
    assert all(s.startswith("https://") and ".gov.in/" in s for s in gstr1.provenance.sources)
    # The pack-fact key, after #339's government files.
    keys = [k for k, _ in pack.keyed_facts()]
    assert "tax_return:IN_GSTR1" in keys
    assert keys.index("tax_return:IN_GSTR1") > max(
        i for i, k in enumerate(keys) if k.startswith("gov_file:")
    )


def test_kind_validation() -> None:
    assert kind().hint(TaxReturnField.TAX_PAID).fix == "Fix it."
    with pytest.raises(ValueError, match="UPPER_SNAKE"):
        kind(code="syn_return")
    with pytest.raises(ValueError, match="at most 48"):
        kind(code="S" * 49)
    with pytest.raises(ValueError, match="trimmed"):
        kind(name=" Synthetic")
    with pytest.raises(ValueError, match="registration type"):
        kind(tax_id_type="vat")
    with pytest.raises(ValueError, match="programme"):
        kind(refund_programme="")
    with pytest.raises(ValueError, match="ISO 4217"):
        kind(currency="eur")
    with pytest.raises(ValueError, match="not negative"):
        kind(tax_tolerance=Decimal("-1"))
    with pytest.raises(ValueError, match="one hint per"):
        kind(hints=_hints()[:-1])
    with pytest.raises(ValueError, match="listed once"):
        kind(hints=(*_hints(), _hints()[0]))
    with pytest.raises(ValueError, match="refund error"):
        kind(
            hints=tuple(
                TaxReturnFieldHint(field=h.field, refund_error="sb001", fix=h.fix) for h in _hints()
            )
        )
    with pytest.raises(ValueError, match="lower_snake"):
        kind(tax_paid_fact="IGST Paid")


def test_codes_unique_in_every_pack() -> None:
    for pack in list_packs():
        codes = [k.code for k in pack.tax_return_kinds]
        assert len(codes) == len(set(codes)), pack.code


def test_every_pack_label_fits_the_upload_column() -> None:
    """The upload stores the pack's label untruncated (#864 review)."""
    from app.models.tax_return import TaxReturnUpload
    from app.services.gov_files.service import pack_label

    width = TaxReturnUpload.__table__.c.pack_code.type.length
    for pack in list_packs():
        assert len(pack_label(pack)) <= width, pack.code
        for state in ("IT", "DE"):
            if pack.code == "EU":
                assert len(pack_label(pack.narrowed_to(state))) <= width
