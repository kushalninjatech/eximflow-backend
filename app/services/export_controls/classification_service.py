"""Export-control classifications of a product (PRD-14; ADR 0284).

Where a product sits on each control list the workspace trades under: a code (`5A002`) or not
listed (EAR99), the list version it was judged against, who decided it, the evidence and when to
look again. The regime must be stated, in force today, by a pack the workspace works with (home,
enabled destinations, the product's origin); the code must have the regime's shape. One live
classification per product and regime: a second is 409 `classification_exists` (change the live
one, or archive it and classify again).

Every write is audited on the product with a `product.export_control.*` event. Order of answers
on a write: role (403, router), product (404), product archived (409), classification (404), its
archive state (409), version (412/428), then the input against the regime (422).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import date, timedelta
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.pagination import MAX_LIMIT
from app.core.permissions import Permission
from app.models.export_controls import ExportControlClassification
from app.models.product import Product
from app.packs.facts import ExportControlRegime
from app.repositories.country_packs import WorkspaceCountryPackRepository
from app.repositories.document import DocumentRepository
from app.repositories.export_controls import ExportControlClassificationRepository
from app.repositories.identity import TenantRepository
from app.schemas.export_controls import ClassificationRead as ClassificationRecord
from app.services.export_controls import (
    REVIEW_DUE_DAYS,
    ClassificationCreate,
    ClassificationList,
    ClassificationUpdate,
    ExportClassificationRead,
    code_invalid,
    describe_regime,
    display_code,
    pack_codes,
    require_listed_code,
    require_regime,
)
from app.services.payments_support import tenant_today
from app.services.product_records import ProductRecords
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

_FIELDS = (
    "regime",
    "code",
    "not_listed",
    "list_version",
    "method",
    "classified_by",
    "evidence_document_id",
    "review_on",
    "notes",
)


def resolve_code(
    regime: ExportControlRegime, code: str | None, not_listed: bool
) -> tuple[str | None, bool]:
    """The (code, not_listed) to store, or 422 `export_control_code_invalid`. The regime's own
    not-listed code (EAR99) given as a code means not listed."""
    if not_listed:
        if code is not None:
            raise code_invalid(regime, copy.EXPORT_CONTROLS["not_listed_with_code"], code)
        return None, True
    if code is None:
        raise code_invalid(regime, copy.EXPORT_CONTROLS["code_missing"], None)
    if regime.not_listed_code is not None and code == regime.not_listed_code:
        return None, True
    require_listed_code(regime, code)
    return code, False


class ExportControlClassificationService:
    def __init__(
        self,
        records: ProductRecords,
        classifications: ExportControlClassificationRepository,
        packs: WorkspaceCountryPackRepository,
        tenants: TenantRepository,
        documents: DocumentRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._p = records
        self._rows = classifications
        self._packs = packs
        self._tenants = tenants
        self._documents = documents
        self._ctx = records.ctx
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self, product_id: uuid.UUID, *, review_due: bool = False, include_archived: bool = False
    ) -> ClassificationList:
        """The product's classifications, newest first. `review_due`: only those whose review date
        is within 30 days or has passed."""
        ensure_can_see_archived(self._permissions, include_archived)
        product = await self._p.product(product_id)
        home, today = await self._home_and_today()
        review_before = today + timedelta(days=REVIEW_DUE_DAYS + 1) if review_due else None
        rows: builtins.list[ExportControlClassification] = []
        cursor: str | None = None
        while True:
            page, cursor = await self._rows.search(
                product_id=product.id,
                review_before=review_before,
                include_archived=include_archived,
                cursor=cursor,
                limit=MAX_LIMIT,
            )
            rows.extend(page)
            if cursor is None:
                break
        codes = pack_codes(home, await self._packs.codes(), product.origin_country)
        return ClassificationList(items=[self._read(r, codes, today) for r in rows])

    # ---------------------------------------------------------------- writes

    async def create(
        self, product_id: uuid.UUID, data: ClassificationCreate
    ) -> ExportClassificationRead:
        product = await self._p.product(product_id, lock=True, write=True)
        home, today = await self._home_and_today()
        codes = pack_codes(home, await self._packs.codes(), product.origin_country)
        regime = require_regime(codes, data.regime, today)
        code, not_listed = resolve_code(regime, data.code, data.not_listed)
        if await self._rows.live_for(product.id, regime.code) is not None:
            raise ConflictError(
                copy.EXPORT_CONTROLS["classification_exists"].format(regime=regime.name),
                context={"product_id": str(product.id), "regime": regime.code},
                details={"code": "classification_exists"},
            )
        await self._check_document(data.evidence_document_id)
        row = await self._rows.add(
            ExportControlClassification(
                tenant_id=self._ctx.tenant_id,
                product_id=product.id,
                regime=regime.code,
                code=code,
                not_listed=not_listed,
                list_version=data.list_version or regime.list_version,
                method=data.method.value,
                classified_by=self._actor(),
                evidence_document_id=data.evidence_document_id,
                review_on=data.review_on,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._rows.refresh(row)
        shown = display_code(regime, row.code, row.not_listed) or ""
        await self._p.record(
            product,
            action=AuditAction.CREATE,
            summary=copy.EXPORT_CONTROLS["classified"].format(
                sku=product.sku, regime=regime.name, code=shown
            ),
            changes=self._changes(row, changes_between({}, self._audit_view(row))),
            event="product.export_control.classified",
            payload=self._payload(row),
        )
        return self._read(row, codes, today)

    async def update(
        self,
        product_id: uuid.UUID,
        classification_id: uuid.UUID,
        data: ClassificationUpdate,
        *,
        expected_version: int,
    ) -> ExportClassificationRead:
        product = await self._p.product(product_id, lock=True, write=True)
        row = await self._classification(product, classification_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        sent = data.model_dump(exclude_unset=True)
        if "method" in sent and sent["method"] is None:
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["value_required"].format(field="method"),
                details={"code": "value_required", "field": "method"},
            )
        home, today = await self._home_and_today()
        codes = pack_codes(home, await self._packs.codes(), product.origin_country)
        before = self._audit_view(row)
        if "code" in sent or "not_listed" in sent:
            regime = require_regime(codes, row.regime, today)
            code, not_listed = resolve_code(regime, *self._merged_code(row, sent))
            if (code, not_listed) != (row.code, row.not_listed):
                row.code, row.not_listed = code, not_listed
                row.classified_by = self._actor()
                if sent.get("list_version") is None:
                    row.list_version = regime.list_version
        if "evidence_document_id" in sent:
            await self._check_document(sent["evidence_document_id"])
            row.evidence_document_id = sent["evidence_document_id"]
        if sent.get("method") is not None:
            row.method = sent["method"].value
        for field in ("review_on", "notes"):
            if field in sent:
                setattr(row, field, sent[field])
        if "list_version" in sent:
            # `null` means the regime's list version in force, as on create.
            row.list_version = (
                sent["list_version"] or require_regime(codes, row.regime, today).list_version
            )
        diff = changes_between(before, self._audit_view(row))
        if not diff:
            return self._read(row, codes, today)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._rows.flush()
        await self._rows.refresh(row)
        regime_now = describe_regime(codes, row.regime, today)
        await self._p.record(
            product,
            summary=copy.EXPORT_CONTROLS["reclassified"].format(
                sku=product.sku, regime=regime_now.name if regime_now else row.regime
            ),
            changes=self._changes(row, diff),
            event="product.export_control.changed",
            payload={**self._payload(row), "fields": sorted(diff)},
        )
        return self._read(row, codes, today)

    async def archive(
        self, product_id: uuid.UUID, classification_id: uuid.UUID, *, expected_version: int
    ) -> None:
        product = await self._p.product(product_id, lock=True, write=True)
        row = await self._classification(product, classification_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        at = clock.now()
        row.archived_at = at
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._rows.flush()
        home, today = await self._home_and_today()
        codes = pack_codes(home, await self._packs.codes(), product.origin_country)
        regime = describe_regime(codes, row.regime, today)
        await self._p.record(
            product,
            action=AuditAction.ARCHIVE,
            summary=copy.EXPORT_CONTROLS["classification_archived"].format(
                sku=product.sku, regime=regime.name if regime else row.regime
            ),
            changes={f"export_control.{row.id}.archived_at": {"from": None, "to": jsonable(at)}},
            event="product.export_control.archived",
            payload=self._payload(row),
        )

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _merged_code(
        row: ExportControlClassification, sent: dict[str, Any]
    ) -> tuple[str | None, bool]:
        """The (code, not_listed) the PATCH asks for: a code sent alone means listed; not listed
        sent alone drops the code."""
        if sent.get("not_listed") is True:
            return sent.get("code"), True
        if "code" in sent:
            return sent["code"], False
        # `not_listed: false` alone keeps the stored code (none, if it was not listed).
        return row.code, False

    def _actor(self) -> uuid.UUID:
        """The person classifying (`classified_by` names a person, never the workspace)."""
        if self._ctx.actor_id is None:  # pragma: no cover - requests always carry a user
            raise PermissionDeniedError(copy.RECORDS["no_access"])
        return self._ctx.actor_id

    async def _home_and_today(self) -> tuple[str | None, date]:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        return (tenant.country if tenant else None), tenant_today(tenant)

    async def _classification(
        self, product: Product, classification_id: uuid.UUID, *, lock: bool = False
    ) -> ExportControlClassification:
        row = await self._rows.get_one(classification_id, lock=lock)
        if row is None or row.product_id != product.id:
            raise NotFoundError(
                copy.EXPORT_CONTROLS["classification_not_found"],
                context={"classification_id": str(classification_id)},
            )
        return row

    async def _check_document(self, document_id: uuid.UUID | None) -> None:
        if document_id is None:
            return
        doc = await self._documents.get_doc(document_id)
        if doc is None or doc.archived_at is not None:
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["document_not_found"],
                context={"document_id": str(document_id)},
                details={"code": "document_not_found"},
            )

    @staticmethod
    def _read(
        row: ExportControlClassification, codes: builtins.list[str], today: date
    ) -> ExportClassificationRead:
        regime = describe_regime(codes, row.regime, today)
        return ExportClassificationRead(
            **ClassificationRecord.model_validate(row).model_dump(),
            regime_name=regime.name if regime else None,
            display_code=display_code(regime, row.code, row.not_listed),
            fact_status=regime.status if regime else None,
        )

    @staticmethod
    def _payload(row: ExportControlClassification) -> dict[str, Any]:
        return {
            "classification_id": str(row.id),
            "regime": row.regime,
            "code": row.code,
            "not_listed": row.not_listed,
        }

    @staticmethod
    def _changes(row: ExportControlClassification, diff: dict[str, Any]) -> dict[str, Any]:
        return {f"export_control.{row.id}.{k}": v for k, v in diff.items()}

    @staticmethod
    def _audit_view(row: ExportControlClassification) -> dict[str, Any]:
        return {f: jsonable(getattr(row, f)) for f in _FIELDS}
