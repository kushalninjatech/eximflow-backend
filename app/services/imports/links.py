"""Which existing party does a contacts row name? Exact rules only, never fuzzy (ADR 0107).

1. A tax ID matches a party holding that id (normalised like the packs do); it wins over a name.
2. Else the name matches a legal or short name exactly (case and spacing ignored), then the legal
   name with legal forms and punctuation removed ("Rhein Chemie GmbH" = "Rhein Chemie").
3. A country narrows the candidates of each step.

No candidate, several candidates or only archived ones are row errors on the field that named
the party, so a wrong link never happens silently.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.core.integration_constants import ImportField
from app.packs.base import normalize_tax_id
from app.services.imports.dedupe import normalize_name
from app.services.imports.values import PartyLink, RowError, row_error


@dataclass(frozen=True, slots=True)
class PartyRef:
    id: uuid.UUID
    legal_name: str
    display_name: str | None
    country: str
    tax_ids: tuple[str, ...]
    archived: bool = False
    roles: tuple[str, ...] = ()


def exact_name(name: str) -> str:
    return " ".join(name.casefold().split())


class PartyDirectory:
    """`PartyResolver` over the workspace's parties, archived ones included (to say so)."""

    def __init__(self, parties: Iterable[PartyRef]) -> None:
        self._by_id: dict[uuid.UUID, PartyRef] = {}
        self._by_tax: dict[str, list[PartyRef]] = defaultdict(list)
        self._by_exact: dict[str, list[PartyRef]] = defaultdict(list)
        self._by_norm: dict[str, list[PartyRef]] = defaultdict(list)
        for party in parties:
            self._by_id[party.id] = party
            for tax in {normalize_tax_id(t) for t in party.tax_ids if t}:
                if tax:
                    self._by_tax[tax].append(party)
            for name in {exact_name(n) for n in (party.legal_name, party.display_name) if n}:
                self._by_exact[name].append(party)
            norm = normalize_name(party.legal_name)
            if norm:
                self._by_norm[norm].append(party)

    def roles(self, party_id: uuid.UUID) -> tuple[str, ...]:
        party = self._by_id.get(party_id)
        return party.roles if party is not None else ()

    def resolve(
        self,
        *,
        name: str | None,
        tax_id: str | None,
        country: str | None,
        name_field: ImportField = ImportField.LEGAL_NAME,
        tax_field: ImportField = ImportField.TAX_ID,
        archived_code: str = "party_archived",
        **params: object,
    ) -> PartyLink | RowError:
        """The one live party a row names. `name_field`/`tax_field` are the row's fields that
        name it (a buyer in an open-balance row, ADR 0112 §3); `archived_code` and `params` say
        why an archived party can't be used."""
        if tax_id and tax_id.strip():
            steps = [self._by_tax.get(normalize_tax_id(tax_id), [])]
            target, value = tax_field, tax_id.strip()
        elif name and name.strip():
            norm = normalize_name(name)
            steps = [
                self._by_exact.get(exact_name(name), []),
                self._by_norm.get(norm, []) if norm else [],
            ]
            target, value = name_field, name.strip()
        else:
            return row_error(name_field, "required")
        archived = False
        for candidates in steps:
            found = _unique(c for c in candidates if country is None or c.country == country)
            live = [c for c in found if not c.archived]
            if len(live) == 1:
                party = live[0]
                return PartyLink(party.id, party.country, party.legal_name)
            if len(live) > 1:
                return row_error(target, "party_ambiguous", value=value, count=len(live))
            archived = archived or bool(found)
        if archived:
            return row_error(target, archived_code, value=value, **params)
        return row_error(target, "party_not_found", value=value)


def _unique(parties: Iterable[PartyRef]) -> Sequence[PartyRef]:
    return list({p.id: p for p in parties}.values())
