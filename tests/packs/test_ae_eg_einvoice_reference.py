"""UAE and Egypt e-invoice reference labels in their verified rows (#527, owner decision of
2026-12-05; supersedes #498's AE and EG register entries)."""

from __future__ import annotations

from datetime import date

import pytest

from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from app.services.invoice_tax.checks import e_invoice_requirement
from app.services.invoice_tax.selection import EInvoiceProblem, e_invoice_problem
from scripts import verify_report as vr

GUIDELINES = (
    "https://mof.gov.ae/wp-content/uploads/2026/10/UAE-Electronic-Invoicing-Guidelines_En.pdf"
)
BTAE_07 = "https://docs.peppol.eu/poac/ae/pint-ae/trn-invoice/semantic-model/btae-07/"
ETA_SUBMIT = "https://sdk.invoicing.eta.gov.eg/einvoicingapi/01-submit-documents/"
ETA_SAMPLE = "TZRKK8MFZCPSTW9XCYWBMKME11"  # acceptedDocuments uuid example in the ETA SDK
RECEIPT_UUID = "afdcc32a0eaa3a054cffcd251884d3e3f4f726b75c8943e7d35fbabc82f05d8a"  # 64 hex
ON = date(2027, 2, 1)  # AE phase 1 live


def _cites(sources: tuple[str, ...], url: str) -> bool:
    return any(s == url or s.startswith(f"{url} (read ") for s in sources)


def test_ac1_ae_label() -> None:
    scheme = get_pack("AE").e_invoice_scheme("UAE_E_INVOICE")
    assert scheme is not None
    assert scheme.reference_label == "UUID (BTAE-07)"
    assert scheme.reference_pattern is None
    assert scheme.status is FactStatus.VERIFIED
    sources = scheme.provenance.sources
    assert _cites(sources, GUIDELINES)
    assert _cites(sources, BTAE_07)
    assert any("BTAE-07" in n and "0235:9900000099" in n for n in scheme.notes)
    assert any("FTA issues no identifier" in n and "IBT-001" in n for n in scheme.notes)


def test_ac2_eg_label_and_pattern() -> None:
    scheme = get_pack("EG").e_invoice_scheme("ETA_E_INVOICE")
    assert scheme is not None
    assert scheme.reference_label == "ETA UUID"
    assert scheme.status is FactStatus.VERIFIED
    assert _cites(scheme.provenance.sources, ETA_SUBMIT)
    pattern = scheme.reference_pattern
    assert pattern is not None
    assert pattern.fullmatch(ETA_SAMPLE)
    assert pattern.fullmatch(ETA_SAMPLE.lower())
    assert pattern.fullmatch(ETA_SAMPLE[:25]) is None
    assert pattern.fullmatch(ETA_SAMPLE + "1") is None
    assert pattern.fullmatch(ETA_SAMPLE[:12] + "-" + ETA_SAMPLE[13:]) is None
    assert pattern.fullmatch(RECEIPT_UUID) is None
    assert pattern.fullmatch("a" * 64) is None
    assert any("26 Latin alphanumeric" in n and "e-receipts" in n for n in scheme.notes)


@pytest.mark.parametrize(
    ("country", "code", "label", "good", "bad"),
    [
        # AE: label only, no pattern (PINT AE states no format), so any non-empty value passes.
        ("AE", "UAE_E_INVOICE", "UUID (BTAE-07)", "ASP-REF-0001", None),
        ("EG", "ETA_E_INVOICE", "ETA UUID", ETA_SAMPLE, RECEIPT_UUID),
    ],
)
def test_ac3_labels_reach_the_check(
    country: str, code: str, label: str, good: str, bad: str | None
) -> None:
    pack = get_pack(country)
    # Recording a reference (invoice_tax/service.py record_e_invoice) checks it against the scheme
    # and audits it under `scheme.reference_label or scheme.name`.
    scheme, problem = e_invoice_problem(pack, code.lower(), f" {good} ", on=ON)
    assert problem is None
    assert scheme is not None
    assert scheme.reference_label == label
    assert (scheme.reference_label or scheme.name) == label != scheme.name
    if bad is not None:
        _, refused = e_invoice_problem(pack, code, bad, on=ON)
        assert refused is EInvoiceProblem.REFERENCE_INVALID
    # The invoice's tax check asks for the reference under the label, not the scheme code.
    treatment = pack.tax_treatment("EXPORT_ZERO_RATED")
    assert treatment is not None
    assert treatment.e_invoice == code
    assert e_invoice_requirement(treatment, in_scope=True, scheme=scheme) == {
        "scheme": code,
        "label": label,
        "required": True,
    }


def test_ac4_register_clean() -> None:
    register, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    ids = {item.id for item in register.items}
    for gone in ("AE-E-INVOICE-REFERENCE", "EG-E-INVOICE-REFERENCE"):
        assert gone not in ids
        assert gone not in rendered
    for path in ("app/packs/ae/facts.py", "app/packs/eg/facts.py"):
        text = (vr.ROOT / path).read_text(encoding="utf-8")
        assert "# --- #498" not in text, path
