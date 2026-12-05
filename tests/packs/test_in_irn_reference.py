"""India's IRN scheme: the 64-hex reference pattern and SEZ supplies in scope (#526).

The verified IRN row was restated on an owner decision (PR #486 pattern): the proposals #498 left
as verify notes and register entries are now facts on the row, sourced from FORM GST INV-01
(Notification 60/2020-Central Tax), the IRP's detailed overview and its official sample JSON.
"""

from __future__ import annotations

from app.packs.facts import Destination, EInvoiceScheme, FactStatus
from app.packs.registry import get_pack
from scripts import verify_report as vr

# The Irn of the official sample signed e-invoice (einvoice1.gst.gov.in/Documents/SampleJson.json).
IRN_SAMPLE = "afdcc32a0eaa3a054cffcd251884d3e3f4f726b75c8943e7d35fbabc82f05d8a"
NOTIFICATION_60 = (
    "https://www.gstcouncil.gov.in/sites/default/files/2024-05/"
    "notfctn-60-central-tax-english-2020.pdf"
)


def _irn() -> EInvoiceScheme:
    scheme = get_pack("IN").e_invoice_scheme("IRN")
    assert scheme is not None
    return scheme


def test_ac1_irn_pattern() -> None:
    pattern = _irn().reference_pattern
    assert pattern is not None
    assert pattern.pattern == "[0-9a-fA-F]{64}"
    assert pattern.fullmatch(IRN_SAMPLE)
    assert pattern.fullmatch(IRN_SAMPLE.upper())
    assert pattern.fullmatch(IRN_SAMPLE[:-1]) is None  # 63 characters
    assert pattern.fullmatch(IRN_SAMPLE + "a") is None  # 65 characters
    assert pattern.fullmatch(IRN_SAMPLE[:-1] + "g") is None  # not hex
    assert pattern.fullmatch("IRN-2026-0001") is None
    assert pattern.fullmatch("") is None


def test_ac2_sez_in_scope() -> None:
    pack = get_pack("IN")
    scheme = _irn()
    assert Destination.SPECIAL_ZONE in scheme.destinations
    for code in ("EXPORT_LUT", "EXPORT_IGST_PAID"):
        treatment = pack.tax_treatment(code)
        assert treatment is not None, code
        assert treatment.e_invoice == "IRN", code
        assert set(treatment.destinations) <= set(scheme.destinations), code
    assert any("SEZWP/SEZWOP" in note for note in scheme.notes)


def test_ac4_register_and_provenance() -> None:
    register, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    ids = {item.id for item in register.items}
    assert "IN-IRN-PATTERN" not in ids
    assert "IN-IRN-SEZ-SUPPLIES" not in ids
    scheme = _irn()
    assert scheme.status is FactStatus.VERIFIED
    assert NOTIFICATION_60 in scheme.provenance.sources
    # #498's proposal block is gone from the pack.
    text = (vr.ROOT / "app/packs/in_/facts.py").read_text(encoding="utf-8")
    assert "# --- #498" not in text
    # Its two verify notes are gone too (their anchor texts, as #498's register entries named them).
    assert "IRN is 64 hexadecimal characters" not in text
    assert "SEZ supplies (SEZWP/SEZWOP) are in the IRN schema" not in text
