"""Screening names against the current lists (ADR 0234 §4) — the public interface.

`NameScreener.screen_names(names)` needs no tenant and stores nothing: it reads the global list
tables, preselects candidates through the index and lets the deterministic matcher decide. The
tenant screening service builds on it, and so can sign-up screening (Build Map row 207): in a
system session, `await NameScreener.on(session).screen_names([company_name])` returns the list
versions checked and every hit, best first. `result.screened` is False when no list is loaded.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from app.core.screening_constants import (
    LISTS,
    AliasStrength,
    ListEntityType,
    ListNameKind,
    MatchType,
    ScreeningListCode,
)
from app.db.session import DbSession
from app.models.sanctions import ScreeningListVersion
from app.repositories.sanctions import CandidateName, ScreeningListRepository
from app.schemas.screening import NameHit, NameScreeningResult, ScreenedList
from app.services.screening.matcher import compare
from app.services.screening.names import NormalisedName, normalise

DEFAULT_CANDIDATE_LIMIT: Final = 300
SCORE_PLACES: Final = Decimal("0.0001")


def screened_lists(versions: Sequence[ScreeningListVersion]) -> list[ScreenedList]:
    return [
        ScreenedList(
            list_code=ScreeningListCode(v.list_code),
            list_name=LISTS[ScreeningListCode(v.list_code)].name,
            version_id=v.id,
            version_label=v.version_label,
            published_at=v.published_at,
        )
        for v in versions
    ]


def versions_key(versions: Sequence[ScreeningListVersion]) -> str:
    """Identifies the set of list versions a screening used."""
    joined = ",".join(sorted(str(v.id) for v in versions))
    return hashlib.sha256(joined.encode()).hexdigest()


class NameScreener:
    def __init__(
        self, lists: ScreeningListRepository, *, candidate_limit: int = DEFAULT_CANDIDATE_LIMIT
    ) -> None:
        self._lists = lists
        self._limit = candidate_limit

    @classmethod
    def on(
        cls, session: DbSession, *, candidate_limit: int = DEFAULT_CANDIDATE_LIMIT
    ) -> NameScreener:
        return cls(ScreeningListRepository(session), candidate_limit=candidate_limit)

    async def current_versions(self) -> list[ScreeningListVersion]:
        return await self._lists.current_versions()

    async def screen_names(
        self,
        names: Sequence[str],
        *,
        versions: Sequence[ScreeningListVersion] | None = None,
    ) -> NameScreeningResult:
        current = list(versions) if versions is not None else await self.current_versions()
        if not current:
            return NameScreeningResult(lists=[], hits=[])
        best: dict[tuple[str, str], NameHit] = {}
        for raw in dict.fromkeys(n for n in names if n and n.strip()):
            query = normalise(raw)
            if query.is_empty:
                continue
            candidates = await self._lists.candidates(
                keys=query.keys, normalized=query.text, joined=query.joined, limit=self._limit
            )
            for candidate in candidates:
                hit = _hit(raw, query, candidate)
                if hit is None:
                    continue
                key = (hit.list_code.value, hit.entry_ref)
                held = best.get(key)
                if held is None or (hit.score, hit.match_type is MatchType.EXACT) > (
                    held.score,
                    held.match_type is MatchType.EXACT,
                ):
                    best[key] = hit
        hits = sorted(best.values(), key=lambda h: (-h.score, h.list_code.value, h.entry_ref))
        return NameScreeningResult(lists=screened_lists(current), hits=hits)


def _hit(raw: str, query: NormalisedName, candidate: CandidateName) -> NameHit | None:
    result = compare(query, normalise(candidate.name), strength=AliasStrength(candidate.strength))
    if result.match_type is None:
        return None
    return NameHit(
        screened_name=raw,
        list_code=ScreeningListCode(candidate.list_code),
        version_id=candidate.version_id,
        version_label=candidate.version_label,
        entry_ref=candidate.source_ref,
        entity_type=ListEntityType(candidate.entity_type),
        listed_name=candidate.primary_name,
        matched_name=candidate.name,
        matched_name_kind=ListNameKind(candidate.kind),
        sub_list=candidate.sub_list,
        programmes=candidate.programmes,
        countries=candidate.countries,
        listed_on=candidate.listed_on,
        score=Decimal(str(result.value)).quantize(SCORE_PLACES),
        match_type=result.match_type,
        entry_fingerprint=candidate.fingerprint,
    )
