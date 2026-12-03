"""The invoice-tax request schemas only normalise: codes are checked by the service, so a bad
code reaches it and gets the ticket's 422 code (ADR 0281)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.invoice_tax import EInvoiceRecord, TaxTreatmentSnapshot
from app.schemas.payments import InvoiceCreate, InvoiceUpdate


def test_e_invoice_record_normalises_scheme_and_reference() -> None:
    record = EInvoiceRecord.model_validate({"scheme": " irn ", "reference": "  abc  "})
    assert (record.scheme, record.reference, record.qr) == ("IRN", "abc", None)


def test_e_invoice_record_leaves_bad_references_to_the_service() -> None:
    record = EInvoiceRecord.model_validate({"scheme": "IRN", "reference": "x" * 500})
    assert len(record.reference) == 500


def test_e_invoice_record_rejects_unknown_fields_and_empty_qr() -> None:
    with pytest.raises(ValidationError):
        EInvoiceRecord.model_validate({"scheme": "IRN", "reference": "a", "extra": 1})
    with pytest.raises(ValidationError):
        EInvoiceRecord.model_validate({"scheme": "IRN", "reference": "a", "qr": "  "})


def test_invoice_update_tax_treatment_code_sent_or_not() -> None:
    sent = InvoiceUpdate.model_validate({"tax_treatment_code": " export_lut "})
    assert sent.tax_treatment_code == "EXPORT_LUT"
    assert "tax_treatment_code" in sent.model_fields_set
    cleared = InvoiceUpdate.model_validate({"tax_treatment_code": None})
    assert "tax_treatment_code" in cleared.model_fields_set
    assert "tax_treatment_code" not in InvoiceUpdate.model_validate({}).model_fields_set


def test_invoice_create_tax_treatment_code_is_optional() -> None:
    so = "01900000-0000-7000-8000-000000000000"
    absent = InvoiceCreate.model_validate({"sales_order_id": so})
    assert "tax_treatment_code" not in absent.model_fields_set
    given = InvoiceCreate.model_validate({"sales_order_id": so, "tax_treatment_code": "x_y"})
    assert given.tax_treatment_code == "X_Y"


def test_snapshot_reads_the_finalise_json() -> None:
    snap = TaxTreatmentSnapshot.model_validate(
        {
            "code": "EXPORT_LUT",
            "name": "Export under LUT",
            "effect": "zero_rated",
            "legal_basis": "CGST Rules r.46",
            "legend": "SUPPLY MEANT FOR EXPORT",
            "legend_verbatim": True,
            "status": "verified",
            "sources": ["https://example.test/rule-46"],
        }
    )
    assert snap.effect is not None
    assert (snap.code, snap.effect.value, snap.legend_verbatim) == (
        "EXPORT_LUT",
        "zero_rated",
        True,
    )
