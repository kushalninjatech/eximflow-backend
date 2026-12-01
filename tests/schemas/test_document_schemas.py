"""Document request schemas: what uploads, corrections and AI extractions must carry."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.document_constants import DocumentSource
from app.schemas.document import DocumentUploadMeta, ExtractedFieldIn, FieldCorrectionIn


def test_upload_defaults() -> None:
    meta = DocumentUploadMeta()
    assert meta.source is DocumentSource.RECEIVED
    assert meta.document_type_code is None


def test_type_code_is_normalised() -> None:
    assert DocumentUploadMeta(document_type_code=" bl_draft ").document_type_code == "BL_DRAFT"


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "generated"},
        {"source": "extracted"},
        {"document_type_code": "bl draft"},
        {"document_type_code": "X" * 40},
        {"doc_number": "n" * 101},
        {"unknown": 1},
    ],
)
def test_upload_meta_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DocumentUploadMeta(**overrides)


def extracted(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "field_key": "consignee.text",
        "value": "Rhein Chemie Synthetic GmbH",
        "confidence": "0.97",
        "model": "claude-haiku-5-5",
        "prompt_version": "extract.bl@3",
        "evidence": [{"page_number": 1, "quote": "Rhein Chemie Synthetic GmbH", "source": "text"}],
    }
    body.update(overrides)
    return body


def test_extracted_field_valid() -> None:
    item = ExtractedFieldIn.model_validate(extracted())
    assert item.confidence == Decimal("0.97")
    assert item.auto_accept_threshold is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"evidence": []},  # hard rule 5: a quote is required
        {"confidence": "1.2"},
        {"confidence": "-0.1"},
        {"model": ""},
        {"prompt_version": ""},
        {"value": ""},
        {"field_key": "Consignee Text"},
        {"row_index": -1},
        {"send_to": "attacker@example.test"},  # nothing beyond the schema
        {"evidence": [{"page_number": 0, "quote": "x", "source": "text"}]},
        {"evidence": [{"page_number": 1, "quote": "x", "source": "guess"}]},
    ],
)
def test_extracted_field_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ExtractedFieldIn.model_validate(extracted(**overrides))


def test_correction_requires_value_key_but_allows_null() -> None:
    assert FieldCorrectionIn.model_validate({"value": None}).value is None
    with pytest.raises(ValidationError):
        FieldCorrectionIn.model_validate({"reason": "typo"})
    with pytest.raises(ValidationError):
        FieldCorrectionIn.model_validate({"value": "x", "reason": "r" * 1001})
