"""Reissue out-of-date documents (ADR 0711, #681).

Reissuing drafts the document again through `ComposeService.generate` with the old document's
parameters, so the new version is `proposed`, joins the same lineage and goes through the normal
check and finalise. A person's overrides are not carried over (master data wins); the response
lists their paths. A document set reissues every issued, current, out-of-date item in one
transaction and swaps the items to the new documents.
"""

from __future__ import annotations

import uuid
from datetime import date

from app.core import copy
from app.core.compose_constants import ComposeDocType, GeneratedStatus
from app.core.exceptions import ConflictError, UnprocessableError
from app.core.http import ensure_version, parse_if_match
from app.core.tenancy import TenantContext
from app.models.compose import GeneratedDocument
from app.repositories.compose import ComposeRepositories
from app.schemas.compose import GeneratedDocumentRead, ReissueRead
from app.schemas.document_set import DocumentSetReissued, DocumentSetReissueRead
from app.services.compose_service import ComposeService
from app.services.document_set_service import DocumentSetService

SUBJECT = "generated_document"
# Types whose print options or own route a plain regeneration can't reproduce.
NOT_SUPPORTED = frozenset({ComposeDocType.LABELS.value, ComposeDocType.REALISATION_REQUEST.value})


class DocumentReissueService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ComposeRepositories,
        *,
        compose: ComposeService,
        sets: DocumentSetService,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._compose = compose
        self._sets = sets

    async def reissue_one(
        self, generated_id: uuid.UUID, *, if_match: str | None, doc_date: date | None
    ) -> ReissueRead:
        old = await self._compose.reissue_source(generated_id)
        await self._check(old)
        ensure_version(parse_if_match(if_match), old.version)
        result = await self._reissue(old, doc_date)
        assert result is not None
        return result

    async def reissue_set(
        self, set_id: uuid.UUID, *, if_match: str | None, doc_date: date | None
    ) -> DocumentSetReissueRead:
        expected = parse_if_match(if_match)
        row, items = await self._sets.begin_reissue(set_id, expected_version=expected)
        flags = await self._sets.staleness_flags([i.document.id for i in items])
        pairs: list[DocumentSetReissued] = []
        swaps: dict[uuid.UUID, uuid.UUID] = {}
        unchanged: list[uuid.UUID] = []
        for item in items:
            document = item.document
            # The item's `out_of_date` flag: issued, current and changed (`reissuable`, #1045).
            if not flags.get(document.id, (False, []))[0]:
                continue
            found = await self._r.generated.by_document(document.id)
            if found is None:
                continue
            # The same path as the single route: entity scope and cost visibility apply.
            old = await self._compose.reissue_source(found.id)
            try:
                await self._check(old)
                result = await self._reissue(old, doc_date, skip_unchanged=True)
            except (ConflictError, UnprocessableError) as exc:
                exc.details = {**(exc.details or {}), "document_id": str(document.id)}
                raise
            if result is None:
                unchanged.append(document.id)
                continue
            new = result.generated_document
            swaps[document.id] = new.document_id
            pairs.append(
                DocumentSetReissued(
                    previous_document_id=document.id,
                    document_id=new.document_id,
                    generated_document_id=new.id,
                )
            )
        if not pairs:
            if unchanged:
                raise ConflictError(
                    copy.REISSUE["unchanged"], details={"code": "reissue_unchanged"}
                )
            raise ConflictError(
                copy.REISSUE["nothing_out_of_date"], details={"code": "nothing_out_of_date"}
            )
        read = await self._sets.finish_reissue(row, items, swaps)
        return DocumentSetReissueRead(document_set=read, reissued=pairs, unchanged=unchanged)

    # ---------------------------------------------------------------- steps

    async def _check(self, old: GeneratedDocument) -> None:
        if old.status != GeneratedStatus.ISSUED.value:
            raise ConflictError(copy.REISSUE["not_issued"], details={"code": "document_not_issued"})
        doc = await self._r.documents.documents.get_doc(old.document_id)
        if doc is None or not doc.is_current:
            raise ConflictError(copy.REISSUE["superseded"], details={"code": "document_superseded"})
        if old.document_type_code in NOT_SUPPORTED:
            raise UnprocessableError(
                copy.REISSUE["not_supported"].format(
                    name=copy.DOCUMENT_TYPES.get(old.document_type_code, old.document_type_code)
                ),
                details={"code": "reissue_not_supported"},
            )

    async def _reissue(
        self, old: GeneratedDocument, doc_date: date | None, *, skip_unchanged: bool = False
    ) -> ReissueRead | None:
        """Draft `old` again. The same bytes as the current version: 409 `reissue_unchanged`, or
        None when `skip_unchanged` (a set leaves such an item as it is)."""
        was_out_of_date = old.out_of_date
        changed = list(old.changed_fields)
        dropped = sorted(old.overrides or {})
        request = await self._compose.reissue_request(old, doc_date)
        new: GeneratedDocumentRead = await self._compose.generate(request)
        if new.id == old.id:
            if skip_unchanged:
                return None
            raise ConflictError(copy.REISSUE["unchanged"], details={"code": "reissue_unchanged"})
        name = copy.DOCUMENT_TYPES.get(old.document_type_code, old.document_type_code)
        await self._r.audit.record(
            self._ctx,
            action="generated_document.reissued",
            subject_type=SUBJECT,
            subject_id=new.id,
            summary=copy.REISSUE["audit"].format(name=name, was_out_of_date=was_out_of_date)[:500],
            changes={
                "from_generated_document_id": str(old.id),
                "out_of_date": was_out_of_date,
                "changed_fields": changed,
            },
        )
        await self._r.events.append(
            self._ctx,
            type="document.reissued",
            subject_type="document",
            subject_id=new.document_id,
            payload={
                "generated_document_id": str(new.id),
                "previous_generated_document_id": str(old.id),
                "document_type_code": old.document_type_code,
                "shipment_id": str(old.shipment_id) if old.shipment_id else None,
                "was_out_of_date": was_out_of_date,
            },
        )
        return ReissueRead(generated_document=new, dropped_overrides=dropped)
