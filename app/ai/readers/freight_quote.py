"""Reader: the freight quote in a forwarder's or carrier's reply (Freight quotes, §8.8).

The reply is untrusted: it is read by a quarantined reader into `FreightQuoteExtraction`. Which
party quoted, the lane and who we write to come from our records, never from the reply.
"""

from __future__ import annotations

from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.freight_quote import FreightQuoteExtraction


class FreightQuoteReader(Reader[FreightQuoteExtraction]):
    task: ClassVar[str] = "freight_quote_extraction"
    output_type = FreightQuoteExtraction


def quote_input(
    texts: list[UntrustedText], *, origin: str, destination: str, equipment: str
) -> ReaderInput:
    """The reply (and any attachment text), plus the lane we asked about (trusted)."""
    return ReaderInput(
        items=texts,
        context={
            "asked_origin": origin,
            "asked_destination": destination,
            "asked_equipment": equipment,
        },
    )


def quote_found(quote: str, text: str) -> bool:
    """A quoted span occurs in the source text (whitespace and case normalised)."""
    needle = " ".join(quote.split()).casefold()
    return bool(needle) and needle in " ".join(text.split()).casefold()
