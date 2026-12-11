"""Pre-alert request and response bodies for the shipment endpoints (#86, BM-90).

`PreAlertRead` and `PreAlertDocument` come from `app/schemas/import_side.py` (#78); the shipment is
named by the path, so these bodies leave `shipment_id` out.
"""

from __future__ import annotations

import uuid
from typing import Self

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.schemas.common import StrictModel
from app.schemas.import_side import PreAlertDocument, PreAlertRead, Ref64, Text100
from app.schemas.money import Notes


def _unique(documents: list[PreAlertDocument]) -> None:
    types = [d.document_type for d in documents]
    if len(set(types)) != len(types):
        raise ValueError("List each document type once.")


class PreAlertInput(StrictModel):
    """A pre-alert recorded by hand on an import shipment."""

    received_at: AwareDatetime
    from_party_id: uuid.UUID | None = None
    transport_doc_no: Ref64 | None = None
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    vessel_or_flight: Text100 | None = None
    documents: list[PreAlertDocument] = Field(default_factory=list, max_length=50)
    notes: Notes | None = None

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.etd is not None and self.eta is not None and self.eta < self.etd:
            raise ValueError("The arrival date can't be before the departure date.")
        _unique(self.documents)
        return self


class PreAlertUpdate(StrictModel):
    """Changes to a pre-alert; only the fields sent change. `documents` replaces the list."""

    received_at: AwareDatetime | None = None
    from_party_id: uuid.UUID | None = None
    transport_doc_no: Ref64 | None = None
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    vessel_or_flight: Text100 | None = None
    documents: list[PreAlertDocument] | None = Field(default=None, max_length=50)
    notes: Notes | None = None

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if "received_at" in self.model_fields_set and self.received_at is None:
            raise ValueError("The date received can't be empty.")
        if "documents" in self.model_fields_set and self.documents is None:
            raise ValueError("Send the documents as a list, or leave them out.")
        if self.documents is not None:
            _unique(self.documents)
        return self


class PreAlertCreated(PreAlertRead):
    """The pre-alert as stored, and the follow-up tasks this request created."""

    tasks_created: list[uuid.UUID] = Field(default_factory=list)


class PreAlertList(BaseModel):
    items: list[PreAlertRead]
