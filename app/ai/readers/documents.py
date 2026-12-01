"""Readers for "Document reading" and "Document check" (ADR 0046, 0047).

Each is a quarantined reader (ADR 0016): untrusted document text or page images in, typed data
out, no tools. Which task a document goes to is decided by code (text vs images, payment advice).
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader
from app.ai.schemas.document_extraction import DocumentReading, DocumentTypeGuess, NameEquivalence


class DocumentTypeReader(Reader[DocumentTypeGuess]):
    task: ClassVar[str] = "document_type"
    output_type = DocumentTypeGuess


class DocumentFieldsReader(Reader[DocumentReading]):
    task: ClassVar[str] = "document_fields"
    output_type = DocumentReading


class PaymentAdviceFieldsReader(Reader[DocumentReading]):
    """Payment advices are the one document whose job is the bank account: not redacted."""

    task: ClassVar[str] = "document_fields_payment"
    output_type = DocumentReading


class VisionFieldsReader(Reader[DocumentReading]):
    task: ClassVar[str] = "document_fields_vision"
    output_type = DocumentReading


class SecondOpinionReader(Reader[DocumentReading]):
    task: ClassVar[str] = "document_fields_second_opinion"
    output_type = DocumentReading


class NameEquivalenceReader(Reader[NameEquivalence]):
    task: ClassVar[str] = "name_equivalence"
    output_type = NameEquivalence
