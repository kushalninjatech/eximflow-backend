"""Reader: up to three tariff (HS) code suggestions for a product (ADR 0456 "Draft with AI"; #97).

The product facts the draft kept (name, description, technical name, CAS, grade, customs
description) are one untrusted data block: they were read from a document or a message, so the
model treats them as data. The country is trusted context (a two-letter code from our records). The
output is `HsSuggestions`; code checks each code against the pack and our headings afterwards
(`AIDraftService._hs_codes`), never the model's word.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.router.router import RouterResult
from app.ai.schemas.hs_suggestions import HsSuggestions
from app.core.tenancy import TenantContext

FACTS_REF = "product_facts"


def suggest_input(facts: Mapping[str, str], country: str) -> ReaderInput:
    """One data block of `label: value` lines; `country` is the tariff the codes are for."""
    text = "\n".join(f"{label}: {value}" for label, value in facts.items())
    return ReaderInput(
        items=[UntrustedText(text=text, source="product", ref=FACTS_REF)],
        context={"tariff_country": country},
    )


class HsSuggestReader(Reader[HsSuggestions]):
    task: ClassVar[str] = "hs_suggest"
    output_type = HsSuggestions

    async def suggest(
        self, ctx: TenantContext, data: ReaderInput, *, workflow: str, node: str
    ) -> RouterResult[HsSuggestions]:
        return await self.read(ctx, data, workflow=workflow, node=node)
