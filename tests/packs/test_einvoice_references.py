"""E-invoice reference labels and patterns per scheme (#498).

Italy's SDI row (to verify) is edited in place; the verified AE and EG rows are not: their
proposed labels and patterns are verify notes plus register entries for the expert. India's IRN
proposals were applied to its verified row on an owner decision (#526, test_in_irn_reference.py).
VN's row was restated on Decree 254/2026 and unlinked from its export treatment by #525


Italy's SDI row (to verify) is edited in place; the verified AE, EG and IN rows are not: their
proposed labels and patterns are verify notes plus register entries for the expert. VN's row was
restated on Decree 254/2026 and unlinked from its export treatment by #525
(tests/packs/test_vn_einvoice.py).
"""

from __future__ import annotations

import re
from functools import cache

from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from scripts import verify_report as vr

V1_10 = (
    "https://www.agenziaentrate.gov.it/portale/documents/d/guest/"
    "allegato-a-specifiche-tecniche-vers-1-10"
)
V1_9_1 = (
    "https://www.agenziaentrate.gov.it/portale/documents/d/guest/"
    "allegato-a-specifiche-tecniche-vers-1-9-1"
)
V1_6 = "Allegato+A+-+Specifiche+tecniche+vers+1.6.pdf"

IRN_SAMPLE = "afdcc32a0eaa3a054cffcd251884d3e3f4f726b75c8943e7d35fbabc82f05d8a"
ETA_SAMPLE = "TZRKK8MFZCPSTW9XCYWBMKME11"
IRN_PATTERN = "[0-9a-fA-F]{64}"
ETA_PATTERN = "[A-Za-z0-9]{26}"

# Register id -> (pack facts.py, anchor phrase, every URL from the ticket's contract row).
ENTRIES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "AE-E-INVOICE-REFERENCE": (
        "app/packs/ae/facts.py",
        "UUID (BTAE-07) is the e-invoice reference",
        (
            "https://mof.gov.ae/wp-content/uploads/2026/10/UAE-Electronic-Invoicing-Guidelines_En.pdf",
            "https://docs.peppol.eu/poac/ae/pint-ae/trn-invoice/semantic-model/btae-07/",
        ),
    ),
    "EG-E-INVOICE-REFERENCE": (
        "app/packs/eg/facts.py",
        "ETA UUID is the e-invoice reference",
        (
            "https://sdk.invoicing.eta.gov.eg/einvoicingapi/01-submit-documents/",
            "https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/",
        ),
    ),
    "IN-IRN-PATTERN": (
        "app/packs/in_/facts.py",
        "IRN is 64 hexadecimal characters",
        (
            "https://www.gstcouncil.gov.in/sites/default/files/2024-05/"
            "notfctn-60-central-tax-english-2020.pdf",
            "https://einvoice1.gst.gov.in/Documents/GST_eInvoiceSystemDetailedOverview.pdf",
            "https://einvoice1.gst.gov.in/Documents/SampleJson.json",
        ),
    ),
    "IN-IRN-SEZ-SUPPLIES": (
        "app/packs/in_/facts.py",
        "SEZ supplies (SEZWP/SEZWOP) are in the IRN schema",
        (
            "https://www.gstcouncil.gov.in/sites/default/files/2024-05/"
            "notfctn-60-central-tax-english-2020.pdf",
        ),
    ),
}


@cache
def _register() -> vr.Register:
    return vr.load_register()


def _entry(item_id: str) -> vr.Item:
    [item] = [i for i in _register().items if i.id == item_id]
    return item


def test_ac1_sdi_cites_current_specifiche() -> None:
    sdi = get_pack("IT").e_invoice_scheme("SDI")
    assert sdi is not None
    assert sdi.status is FactStatus.TO_VERIFY
    assert sdi.reference_label == "Identificativo SdI"
    sources = sdi.provenance.sources
    assert any(s.startswith(f"{V1_10} (read ") for s in sources)
    assert any(s.startswith(f"{V1_9_1} (read ") for s in sources)
    assert not any(V1_6 in s for s in sources)
    assert any("lotto" in n and "shares one id" in n for n in sdi.notes)
    assert any("ricevuta di scarto" in n and "non emesse" in n for n in sdi.notes)
    assert "v1.10" in (sdi.provenance.verify or "")
    # The register entry follows the row.
    entry = _entry("EU-IT-SDI")
    assert V1_10 in entry.source
    assert V1_9_1 in entry.source
    assert V1_6 not in entry.source
    assert "lotto" in entry.assumed
    assert "non emesse" in entry.assumed


def test_ac1_sdi_pattern_bounds() -> None:
    sdi = get_pack("IT").e_invoice_scheme("SDI")
    assert sdi is not None
    assert sdi.reference_pattern is not None
    pattern = sdi.reference_pattern
    assert pattern.pattern == "[A-Za-z0-9]{1,36}"
    assert pattern.fullmatch("1234567890")
    assert pattern.fullmatch("A")
    assert pattern.fullmatch("A" * 36)
    assert pattern.fullmatch("") is None
    assert pattern.fullmatch("A" * 37) is None
    assert pattern.fullmatch("123-456") is None


def test_ac2_verified_rows_stay_verified() -> None:
    for country, code in (
        ("AE", "UAE_E_INVOICE"),
        ("EG", "ETA_E_INVOICE"),
        ("IN", "IRN"),
    ):
        pack = get_pack(country)
        scheme = pack.e_invoice_scheme(code)
        assert scheme is not None, (country, code)
        assert scheme.status is FactStatus.VERIFIED, (country, code)
        # Proposals live in the register, not in the rows.
        if country != "IN":  # IN's label and pattern are verified (#526)
            assert scheme.reference_label is None, country
            assert scheme.reference_pattern is None, country
        assert any(t.e_invoice == code for t in pack.tax_treatments), (country, code)
    # The linked treatments keep their status (AE's export treatment was already to verify, #126).
    for country, treatment in (
        ("EG", "EXPORT_ZERO_RATED"),
        ("VN", "EXPORT_ZERO_RATED"),
        ("IN", "EXPORT_LUT"),
        ("IN", "EXPORT_IGST_PAID"),
    ):
        row = get_pack(country).tax_treatment(treatment)
        assert row is not None, (country, treatment)
        assert row.status is FactStatus.VERIFIED, (country, treatment)
    ae_export = get_pack("AE").tax_treatment("EXPORT_ZERO_RATED")
    assert ae_export is not None
    assert ae_export.e_invoice == "UAE_E_INVOICE"


def test_ac3_register_entries_marked_and_sourced() -> None:
    _, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    for item_id, (path, phrase, urls) in ENTRIES.items():
        entry = _entry(item_id)
        assert entry.expert == "tax adviser", item_id
        assert any(a.path == path and a.text == phrase for a in entry.anchors), item_id
        assert path in result.marked_in.get(item_id, []), item_id
        for url in urls:
            assert url in entry.source, (item_id, url)
        assert "read 2026-12-05" in entry.source, item_id
        # The note sits in the delimited #498 block at the end of the pack's facts.py.
        text = (vr.ROOT / path).read_text(encoding="utf-8")
        block = text[text.rindex("# --- #498 ") :]
        assert block.rstrip().endswith("# --- end #498"), path
        assert any(vr.MARKER in line and phrase in line for line in block.splitlines()), item_id


def test_ac4_proposed_patterns_match_official_samples() -> None:
    assert re.fullmatch(IRN_PATTERN, IRN_SAMPLE)
    assert re.fullmatch(ETA_PATTERN, ETA_SAMPLE)
    # The e-receipt hash uuid and the 42-character longId are not the invoice reference.
    assert re.fullmatch(ETA_PATTERN, "TZRKK8MFZCPSTW9XCYWBMKME10ABC1231602681697") is None
    assert re.fullmatch(ETA_PATTERN, IRN_SAMPLE) is None
    assert ETA_PATTERN in _entry("EG-E-INVOICE-REFERENCE").assumed
    assert ETA_SAMPLE in _entry("EG-E-INVOICE-REFERENCE").assumed
