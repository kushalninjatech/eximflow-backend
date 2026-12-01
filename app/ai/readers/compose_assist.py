"""Reader: the optional AI assist of document drafting (ADR 0053). Off by default.

The LC's 45A text came from a bank message, so it is untrusted and goes through a quarantined
reader like any message. Our own order lines are passed as a data block too (they are free text a
person typed). The output is checked deterministically before anything is used: the variant must be
one we offered and the quote must occur verbatim in 45A.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.compose_assist import ComposeAssist

_WS = re.compile(r"\s+")


class ComposeAssistReader(Reader[ComposeAssist]):
    task: ClassVar[str] = "compose_assist"
    output_type = ComposeAssist


def assist_input(
    *,
    doc_type: str,
    variants: Sequence[str],
    lc_goods_description: str | None,
    order_lines: Sequence[str],
    lc_ref: str | None = None,
) -> ReaderInput:
    items = [UntrustedText(text="\n".join(order_lines), source="order_lines")]
    if lc_goods_description:
        items.insert(0, UntrustedText(text=lc_goods_description, source="lc_45a", ref=lc_ref))
    return ReaderInput(
        items=items,
        context={
            "document_type": doc_type,
            "variants": ",".join(variants),
            "letter_of_credit": "yes" if lc_goods_description else "no",
        },
    )


def _squash(text: str) -> str:
    return _WS.sub(" ", text).strip()


def verified_quote(quote: str | None, source: str | None) -> str | None:
    """The quote as it appears in 45A (whitespace-normalised), or None if it isn't there."""
    if not quote or not source:
        return None
    q = _squash(quote)
    if len(q) < 3:
        return None
    return q if q in _squash(source) else None
