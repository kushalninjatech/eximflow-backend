"""Which declarations a generated document prints (ADR 0124): the `_global` pack's, less those a
country declaration replaces, then the issuing company's country pack's own. Pure."""

from __future__ import annotations

from dataclasses import dataclass

from app.packs.base import DeclarationFacts, DocumentDeclaration
from app.packs.registry import GLOBAL_CODE, PACKS, get_pack


@dataclass(frozen=True, slots=True)
class ResolvedDeclaration:
    code: str
    text: str
    # The catalog key of a translatable version, when the wording is generic.
    label: str | None = None


def declarations_for(
    country: str | None, facts: DeclarationFacts
) -> tuple[ResolvedDeclaration, ...]:
    """The declarations a document of `facts.document_type` issued from `country` prints, in
    order: global ones first, then the country's."""
    base = PACKS[GLOBAL_CODE]
    pack = get_pack(country)
    own: tuple[DocumentDeclaration, ...] = (
        pack.document_declarations if pack.code != GLOBAL_CODE else ()
    )
    applying = [d for d in own if d.applies(facts)]
    replaced = {code for d in applying for code in d.replaces}
    out = [
        ResolvedDeclaration(d.code, d.render(facts), d.label)
        for d in base.document_declarations
        if d.code not in replaced and d.applies(facts)
    ]
    out += [ResolvedDeclaration(d.code, d.render(facts), d.label) for d in applying]
    return tuple(out)
