"""Is an issued generated document still what master data says? (ADR 0711)

The document stays frozen. This compares the `master` block it was built from (`base_context`
when a person changed values, else `context`) with the `master` the compose loader builds now for
the same type, subject, language and options, and keeps the result on the row: `out_of_date`,
`changed_fields`, `staleness_checked_at`. It runs from a timer, never inside the writer's
transaction, and never bumps `version` (the data editor's ETag).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.core.compose_constants import (
    STALENESS_IGNORED,
    ComposeDocType,
    GeneratedStatus,
)
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.compose import GeneratedDocument
from app.repositories.compose import (
    STALENESS_CANDIDATE_CAP,
    STALENESS_RECENT_DAYS,
    ComposeRepositories,
    GeneratedStalenessRepository,
)
from app.schemas.compose import GenerateRequest
from app.services.compose.staleness import changed_paths

if TYPE_CHECKING:
    from app.services.compose_service import ComposeService

log = get_logger("compose.staleness")

# Subject kinds a check can start from (the event's subject type).
SUBJECT_SHIPMENT = "shipment"
SUBJECT_SALES_ORDER = "sales_order"
SUBJECT_INVOICE = "invoice"
SUBJECT_PARTY = "party"
# Our own company: the profile (tenant), a legal entity or a company bank account.
COMPANY_SUBJECTS = frozenset({"legal_entity", "tenant", "company_bank_account"})
SUBJECTS = frozenset(
    {SUBJECT_SHIPMENT, SUBJECT_SALES_ORDER, SUBJECT_INVOICE, SUBJECT_PARTY, *COMPANY_SUBJECTS}
)
# A per-container VGM prints one container's declaration, which the loader doesn't rebuild.
_PER_DOCUMENT_IGNORED = {ComposeDocType.VGM.value: ("vgm",)}


class ComposeStalenessService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ComposeRepositories,
        compose_service_factory: Callable[[], ComposeService],
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._candidates = GeneratedStalenessRepository(repos.generated.db)
        self._factory = compose_service_factory

    async def check_subject(self, subject_type: str, subject_id: uuid.UUID) -> int:
        """Recheck the issued documents a change to this record can affect; the number of
        documents whose flag changed."""
        rows = await self._rows(subject_type, subject_id)
        if len(rows) > STALENESS_CANDIDATE_CAP:
            log.warning(
                "staleness_capped",
                subject_type=subject_type,
                subject_id=str(subject_id),
                cap=STALENESS_CANDIDATE_CAP,
            )
            rows = rows[:STALENESS_CANDIDATE_CAP]
        changed = 0
        for row in rows:
            if await self.check(row):
                changed += 1
        return changed

    async def check(self, generated: GeneratedDocument) -> bool:
        """Recompute one document's flag; True when `out_of_date` flipped."""
        if generated.status != GeneratedStatus.ISSUED.value:
            return False
        now = clock.now()
        try:
            after = await self._master_now(generated)
        except AppError as exc:
            # The record is cancelled or a guard refuses: keep the flags, note the check.
            generated.staleness_checked_at = now
            await self._r.generated.db.flush()
            log.info(
                "staleness_source_unavailable",
                generated_document_id=str(generated.id),
                code=exc.__class__.__name__,
            )
            return False
        baseline = (
            generated.base_context if generated.base_context is not None else generated.context
        )
        before = baseline.get("master") or {}
        ignore = (*STALENESS_IGNORED, *_PER_DOCUMENT_IGNORED.get(generated.document_type_code, ()))
        paths = changed_paths(before, after, ignore=ignore)
        flipped = bool(paths) != generated.out_of_date
        if list(generated.changed_fields) != paths:
            generated.changed_fields = paths
        generated.out_of_date = bool(paths)
        generated.staleness_checked_at = now
        await self._r.generated.db.flush()
        if flipped:
            await self._r.events.append(
                self._ctx,
                type="document.out_of_date_changed",
                subject_type="document",
                subject_id=generated.document_id,
                payload={
                    "generated_document_id": str(generated.id),
                    "document_type_code": generated.document_type_code,
                    "shipment_id": str(generated.shipment_id) if generated.shipment_id else None,
                    "out_of_date": generated.out_of_date,
                    "changed_count": len(paths),
                },
            )
        return flipped

    # ------------------------------------------------------------------ steps

    async def _master_now(self, row: GeneratedDocument) -> dict[str, Any]:
        from app.services.compose.loader import stored_purpose  # --- #680
        from app.services.compose_service import ResolvedTemplate, _tenant_resolved

        request = GenerateRequest(
            type=ComposeDocType(row.document_type_code),
            shipment_id=row.shipment_id,
            sales_order_id=None if row.shipment_id else row.sales_order_id,
            quotation_id=None if row.shipment_id or row.sales_order_id else row.quotation_id,
            purchase_order_id=(
                None
                if row.shipment_id or row.sales_order_id or row.quotation_id
                else row.purchase_order_id
            ),
            inspection_id=row.inspection_id if row.document_type_code == "COA" else None,
            realisation_request_id=(  # --- #291
                row.realisation_request_id
                if row.document_type_code == "REALISATION_REQUEST"
                else None
            ),
            template_id=None,
            language=row.locale,
            purpose=stored_purpose(row.context),  # --- #680
        )
        template: ResolvedTemplate | None = None
        stored = await self._candidates.template(row.template_id) if row.template_id else None
        if stored is not None:
            template = _tenant_resolved(stored)
        else:
            template = ResolvedTemplate(
                source="builtin",
                ref=row.template_ref,
                variant=row.variant,
                locale=row.locale,
                template_id=None,
                letterhead_lines=(),
                logo_document_id=None,
            )
        loaded = await self._factory()._load(request, template)
        master: dict[str, Any] = loaded.master.model_dump(mode="json")
        return master

    async def _rows(self, subject_type: str, subject_id: uuid.UUID) -> list[GeneratedDocument]:
        since = clock.now() - timedelta(days=STALENESS_RECENT_DAYS)
        if subject_type == SUBJECT_SHIPMENT:
            return await self._candidates.for_shipment(subject_id)
        if subject_type == SUBJECT_SALES_ORDER:
            return await self._candidates.for_sales_order(subject_id)
        if subject_type == SUBJECT_INVOICE:
            return await self._candidates.for_invoice(subject_id)
        if subject_type == SUBJECT_PARTY:
            return await self._candidates.for_party(subject_id, since=since)
        if subject_type in COMPANY_SUBJECTS:
            return await self._candidates.recent(since=since)
        return []
