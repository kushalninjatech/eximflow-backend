"""Output schemas the model router can produce, by the name `tasks.yaml` and prompts reference.

A schema name carries its version (`message_intent.v1`). Changing a schema's shape means a new
name, so stored `ai_runs.output` rows stay interpretable.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.ai.schemas.buyer_po import BuyerPoExtraction
from app.ai.schemas.compose_assist import ComposeAssist
from app.ai.schemas.document_extraction import DocumentReading, DocumentTypeGuess, NameEquivalence
from app.ai.schemas.freight_quote import FreightQuoteExtraction
from app.ai.schemas.import_column_mapping import ImportColumnMapping
from app.ai.schemas.intake import (
    IntakeClassification,
    MessageTranslation,
    ReplyDraft,
    RequirementExtraction,
)
from app.ai.schemas.message_intent import MessageIntent
from app.ai.schemas.payment_advice import PaymentAdviceExtraction
from app.ai.schemas.recovery_wording import RecoveryWording

OUTPUT_SCHEMAS: dict[str, type[BaseModel]] = {
    "message_intent.v1": MessageIntent,
    "import_column_mapping.v1": ImportColumnMapping,
    "document_type.v1": DocumentTypeGuess,
    "document_reading.v1": DocumentReading,
    "name_equivalence.v1": NameEquivalence,
    "message_translation.v1": MessageTranslation,
    "intake_classification.v1": IntakeClassification,
    "requirement_extraction.v1": RequirementExtraction,
    "reply_draft.v1": ReplyDraft,
    "compose_assist.v1": ComposeAssist,
    "freight_quote_extraction.v1": FreightQuoteExtraction,
    "recovery_wording.v1": RecoveryWording,
    "payment_advice_extraction.v1": PaymentAdviceExtraction,
    "buyer_po_extraction.v1": BuyerPoExtraction,
}


class UnknownOutputSchemaError(KeyError):
    pass


def resolve_output_schema(name: str) -> type[BaseModel]:
    try:
        return OUTPUT_SCHEMAS[name]
    except KeyError:
        raise UnknownOutputSchemaError(name) from None


def schema_name_of(output_type: type[BaseModel]) -> str | None:
    for name, model in OUTPUT_SCHEMAS.items():
        if model is output_type:
            return name
    return None
