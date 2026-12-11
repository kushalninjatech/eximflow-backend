"""Pre-alert bodies and helpers that need no database (#86)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.pre_alerts import PreAlertInput, PreAlertUpdate
from app.services.import_side.pre_alerts import _lower_first

NOW = "2026-12-02T08:00:00Z"


def test_sentence_case_names_read_naturally() -> None:
    assert _lower_first("Packing list") == "packing list"
    assert _lower_first("CMR") == "CMR"
    assert _lower_first("Bill of Lading") == "bill of lading"
    assert _lower_first("Road consignment note (CMR)") == "road consignment note (CMR)"


def test_input_refuses_backwards_dates_and_repeated_documents() -> None:
    with pytest.raises(ValidationError):
        PreAlertInput.model_validate(
            {"received_at": NOW, "etd": "2026-12-10T00:00:00Z", "eta": "2026-12-09T00:00:00Z"}
        )
    with pytest.raises(ValidationError):
        PreAlertInput.model_validate(
            {"received_at": NOW, "documents": [{"document_type": "ci"}, {"document_type": "CI"}]}
        )


def test_input_refuses_unknown_fields_and_normalises_document_codes() -> None:
    with pytest.raises(ValidationError):
        PreAlertInput.model_validate({"received_at": NOW, "shipment_id": "x"})
    parsed = PreAlertInput.model_validate(
        {"received_at": NOW, "documents": [{"document_type": " pl "}]}
    )
    assert parsed.documents[0].document_type == "PL"


def test_update_cannot_blank_required_fields() -> None:
    with pytest.raises(ValidationError):
        PreAlertUpdate.model_validate({"received_at": None})
    with pytest.raises(ValidationError):
        PreAlertUpdate.model_validate({"documents": None})
    assert PreAlertUpdate.model_validate({"notes": None}).notes is None
