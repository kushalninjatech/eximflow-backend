"""Reader: a bank's (or buyer's) payment advice email (Collections, ADR 0063).

The advice is untrusted: a quarantined reader with no tools returns `PaymentAdviceExtraction`.
The result only ever becomes a suggested `POST /payments` body for a person to check; money is
never applied automatically, and the payer comes from the conversation's party in master data.
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.payment_advice import PaymentAdviceExtraction


class PaymentAdviceReader(Reader[PaymentAdviceExtraction]):
    task: ClassVar[str] = "payment_advice_extraction"
    output_type = PaymentAdviceExtraction


def advice_input(texts: list[UntrustedText], *, expected_currencies: list[str]) -> ReaderInput:
    """The message text, plus the currencies of the payer's open invoices (trusted context)."""
    return ReaderInput(
        items=texts, context={"open_invoice_currencies": ", ".join(expected_currencies) or "-"}
    )
