"""Reader: a buyer's purchase order document (ADR 0136; "Document reading").

The PO's text is untrusted: it is read by a quarantined reader (no tools, typed output) into
`BuyerPoExtraction`, every value with a verbatim quote and a page. The comparison with our
quotation, the decisions and the order's confirmation never depend on the model: they use the
values a person can check against the evidence.
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.buyer_po import BuyerPoExtraction


class BuyerPoReader(Reader[BuyerPoExtraction]):
    task: ClassVar[str] = "buyer_po_extraction"
    output_type = BuyerPoExtraction


def po_input(
    pages: list[tuple[int, str]], *, document_ref: str, currency: str | None
) -> ReaderInput:
    """One untrusted block per page (so quotes name their page), plus the quotation's currency
    from our records as trusted context."""
    return ReaderInput(
        items=[
            UntrustedText(
                text=f"[page {number}]\n{text}", source="pdf", ref=f"{document_ref}#p{number}"
            )
            for number, text in pages
        ],
        context={"quoted_currency": currency} if currency else {},
    )
