"""Open a record by its number (SH-03 command palette) and search across records (SH-04).

Both look only at kinds of record the caller's role may read, inside the caller's workspace
(RLS), and skip archived records. Lookup is an exact, case-insensitive match on numbers and
references (shipment, quotation, order, PI, invoice and PO numbers, booking, container and BL
numbers, LC and document numbers, SKUs); search ranks trigram similarity, with exact and prefix
matches first.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.core import copy
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.subjects import SubjectType
from app.repositories.subjects import Hit, SubjectRepository, searchable_types
from app.schemas.search import LookupRead, SearchHitRead, SearchPage
from app.services.record_support import subject_ref
from app.services.subject_access import SubjectAccess

MIN_QUERY = 2
LOOKUP_LIMIT = 10
# Deep pages of a fuzzy search are noise; refine the query instead.
MAX_OFFSET = 500


class SearchService:
    def __init__(self, access: SubjectAccess, subjects: SubjectRepository) -> None:
        self._access = access
        self._subjects = subjects

    def _types(self, wanted: Sequence[SubjectType] | None) -> list[SubjectType]:
        allowed = [t for t in self._access.readable() if t in searchable_types()]
        if wanted:
            allowed = [t for t in allowed if t in set(wanted)]
        return allowed

    async def lookup(self, ref: str) -> LookupRead:
        needle = ref.strip()
        if len(needle) < MIN_QUERY:
            raise BadRequestError(copy.SEARCH["too_short"])
        hits = await self._subjects.lookup(needle, self._types(None), limit=LOOKUP_LIMIT)
        if not hits:
            raise NotFoundError(copy.SEARCH["no_match"], context={"ref": needle})
        return LookupRead(ref=needle, matches=await self._reads(hits))

    async def search(
        self,
        q: str,
        types: Sequence[SubjectType] | None,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> SearchPage:
        text = q.strip()
        if len(text) < MIN_QUERY:
            raise BadRequestError(copy.SEARCH["too_short"])
        offset = 0
        if cursor is not None:
            (value,) = decode_cursor(cursor, arity=1)
            if not isinstance(value, int) or value < 0 or value > MAX_OFFSET:
                raise BadRequestError(copy.REFERENCE["bad_cursor"])
            offset = value
        size = clamp_limit(limit)
        hits = await self._subjects.search(text, self._types(types), offset=offset, limit=size + 1)
        more = len(hits) > size and offset + size < MAX_OFFSET
        items = await self._reads(hits[:size])
        return SearchPage(
            items=items, next_cursor=encode_cursor((offset + size,)) if more else None
        )

    async def _reads(self, hits: Sequence[Hit]) -> list[SearchHitRead]:
        subjects = await self._access.visible((h.type, h.id) for h in hits)
        out: list[SearchHitRead] = []
        for h in hits:
            ref = subject_ref(subjects.get((h.type, h.id)))
            if ref is None:
                continue
            out.append(
                SearchHitRead(
                    subject=ref,
                    subject_type=h.type,
                    subject_id=h.id,
                    matched_on=h.matched_on,
                    matched_on_label=copy.MATCHED_ON_LABELS.get(h.matched_on, h.matched_on),
                    matched_text=h.matched_text,
                    score=round(h.score, 4),
                )
            )
        return out
