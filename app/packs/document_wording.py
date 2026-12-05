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
    country: str | None, facts: DeclarationFacts, *, treatment: bool = False
) -> tuple[ResolvedDeclaration, ...]:
    """The declarations a document of `facts.document_type` issued from `country` prints, in
    order: global ones first, then the country's. `treatment`: the document's invoice has a tax
    treatment, whose legend replaces the declarations flagged `superseded_by_treatment` (#66)."""
    if treatment:  # --- #66 invoice legends
        return without_superseded(country, declarations_for(country, facts))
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


# --- #66 invoice legends
from collections.abc import Iterable  # noqa: E402
from typing import Protocol  # noqa: E402


def superseded_by_treatment(country: str | None) -> frozenset[str]:
    """Codes of the declarations (`_global`'s and `country`'s) that an invoice's tax treatment
    legend replaces: a document of an invoice with a treatment prints the legend instead, so it
    never carries two endorsements. Documents of invoices without one keep them."""
    pack = get_pack(country)
    own = pack.document_declarations if pack.code != GLOBAL_CODE else ()
    return frozenset(
        d.code
        for d in (*PACKS[GLOBAL_CODE].document_declarations, *own)
        if d.superseded_by_treatment
    )


class _Coded(Protocol):
    @property
    def code(self) -> str: ...


def without_superseded[D: _Coded](country: str | None, declarations: Iterable[D]) -> tuple[D, ...]:
    """`declarations` (built from `country`'s pack) less those a treatment legend replaces. The
    one skip rule: `declarations_for(treatment=True)` and the compose loader (which filters
    declarations built before the invoice was known) both call it. Callers apply it only when
    the legend actually prints, so the document never ends up with no endorsement at all."""
    skip = superseded_by_treatment(country)
    return tuple(d for d in declarations if d.code not in skip)


# --- end #66
