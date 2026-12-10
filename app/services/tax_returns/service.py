"""Tax returns read back for the refund pre-check (#864; India: GSTR-1 Table 6A against the IGST
refund claims).

A person uploads the return downloaded from the tax portal. The kind comes from the packs of the
workspace's entities; the pack's pure `parse` reads the file; the return's tax id must be a live
registration of exactly one entity, whose pack must declare the kind. The lines are stored as a
new version for (kind, tax id, period), superseding the previous one, which is kept; the same file
again changes nothing. The check is computed on every read from the current upload and the
entity's open refund claims (never stored): records change. Nothing is filed or sent anywhere.
"""

from __future__ import annotations

import calendar
import hashlib
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from app.core import clock
from app.core.constants import AuditAction
from app.core.copy.tax_returns import TAX_RETURN_EVENTS, TAX_RETURNS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.payment_constants import IncentiveStatus
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.models.tax_return import TaxReturnLine, TaxReturnUpload
from app.packs.base import CountryPack
from app.packs.gov_files import GovFileFormat
from app.packs.registry import get_pack
from app.packs.tax_returns import TaxReturnFormatError, TaxReturnKind, TaxReturnParsed
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.tax_return import (
    OpenClaim,
    TaxReturnLineRepository,
    TaxReturnRepository,
    TaxReturnUploadConflictError,
)
from app.schemas.pagination import Page
from app.schemas.tax_returns import (
    TaxReturnCheckCounts,
    TaxReturnCheckRead,
    TaxReturnLineRead,
    TaxReturnUploadRead,
)
from app.services.entity_support import resolve_entity
from app.services.gov_files.service import pack_label
from app.services.imports.tabular import XLSX_MAGIC
from app.services.payments.shipping_bills import ShippingBillDirectory
from app.services.tax_returns.matcher import ClaimCandidate, match

log = get_logger("tax_returns")

SUBJECT: Final = "tax_return_upload"
UPLOADED: Final = "tax_return.uploaded"
MAX_BYTES: Final = 5 * 1024 * 1024  # as gov_files.service.MAX_BYTES
# The claims the check covers: open, not yet paid out or closed (orchestrator s16 decision).
OPEN_STATUSES: Final = (
    IncentiveStatus.ELIGIBLE.value,
    IncentiveStatus.BLOCKED.value,
    IncentiveStatus.CLAIMED.value,
)
_SPREADSHEET_NAMES: Final = (".xlsx", ".xls", ".xlsm", ".csv", ".zip")
_OLE_MAGIC: Final = b"\xd0\xcf\x11\xe0"  # legacy .xls


def _error(key: str, message: str | None = None, **details: Any) -> UnprocessableError:
    return UnprocessableError(message or TAX_RETURNS[key], details={"code": key, **details})


def _unreadable(reason: str, detail: str) -> UnprocessableError:
    return _error(
        "tax_return_unreadable",
        TAX_RETURNS["tax_return_unreadable"].format(detail=detail),
        reason=reason,
    )


def _upload_read(upload: TaxReturnUpload) -> TaxReturnUploadRead:
    return TaxReturnUploadRead.model_validate(upload)


def _month(period: str) -> tuple[date, date]:
    year, month = int(period[:4]), int(period[5:7])
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


class TaxReturnService:
    def __init__(
        self,
        ctx: TenantContext,
        uploads: TaxReturnRepository,
        lines: TaxReturnLineRepository,
        entities: LegalEntityRepository,
        bills: ShippingBillDirectory,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._uploads = uploads
        self._lines = lines
        self._entities = entities
        self._bills = bills
        self._audit = audit
        self._events = events

    # ================================================================ kinds

    async def _declared(self, code: str, on: date) -> TaxReturnKind:
        """A kind some live entity's pack declares (422 `tax_return_kind_unknown`)."""
        countries = dict.fromkeys(
            e.country.strip().upper() for e in await self._entities.all_live()
        )
        for country in countries:
            kind = get_pack(country).tax_return_kind(code, on)
            if kind is not None:
                return kind
        raise _error("tax_return_kind_unknown", kind_code=code)

    async def _entity_pack(self, entity_id: uuid.UUID) -> CountryPack | None:
        entity = await self._entities.get_live(entity_id)
        return get_pack(entity.country) if entity is not None else None

    def _require_scope(self, entity_id: uuid.UUID) -> None:
        if not self._uploads.in_scope(entity_id):
            raise EntityForbiddenError(entity_id)

    # ================================================================ upload

    def _parse(self, kind: TaxReturnKind, filename: str, data: bytes) -> TaxReturnParsed:
        if len(data) > MAX_BYTES:
            raise _error(
                "tax_return_too_large",
                TAX_RETURNS["tax_return_too_large"].format(limit_mb=MAX_BYTES // 2**20),
            )
        if not data.strip():
            raise _unreadable("empty", TAX_RETURNS["reason_empty"])
        if kind.format is GovFileFormat.JSON and (
            data.startswith((XLSX_MAGIC, _OLE_MAGIC))
            or filename.lower().rsplit("/", 1)[-1].endswith(_SPREADSHEET_NAMES)
        ):
            raise _error(
                "tax_return_format",
                TAX_RETURNS["tax_return_format"].format(
                    name=kind.name, format=kind.format.value.upper()
                ),
                format=kind.format.value,
            )
        try:
            return kind.parse(data)
        except TaxReturnFormatError as err:
            raise _unreadable(err.code, err.detail) from err
        except Exception as err:
            # The pack's reader choked on a malformed or hostile file (nesting too deep, ...).
            # Log the class only, never the content.
            log.info("tax_return_parse_failed", kind_code=kind.code, error=type(err).__name__)
            raise _unreadable("unreadable", TAX_RETURNS["reason_unreadable"]) from err

    async def upload(
        self, kind_code: str, filename: str, data: bytes
    ) -> tuple[TaxReturnUploadRead, bool]:
        """Store the return as the new current version; `(upload, created)`. The same file as the
        current version returns that version and stores nothing."""
        today = clock.now().date()
        code = kind_code.strip().upper()
        declared = await self._declared(code, today)
        parsed = self._parse(declared, filename, data)
        tax_id = parsed.header.tax_id
        holders = await self._uploads.entities_with_tax_id(declared.tax_id_type, tax_id)
        if not holders:
            raise _error(
                "tax_return_tax_id_unknown",
                TAX_RETURNS["tax_return_tax_id_unknown"].format(
                    type=declared.tax_id_type, tax_id=tax_id
                ),
                tax_id=tax_id,
            )
        if len(holders) > 1:
            raise _error(
                "tax_return_tax_id_ambiguous",
                TAX_RETURNS["tax_return_tax_id_ambiguous"].format(
                    type=declared.tax_id_type, tax_id=tax_id
                ),
                tax_id=tax_id,
            )
        entity_id = holders[0]
        self._require_scope(entity_id)
        pack = await self._entity_pack(entity_id)
        kind = pack.tax_return_kind(code, today) if pack is not None else None
        if pack is None or kind is None:
            raise _error("tax_return_kind_unknown", kind_code=code)

        sha256 = hashlib.sha256(data).hexdigest()
        period = parsed.header.period
        current = await self._uploads.current(
            kind_code=kind.code, tax_id=tax_id, period=period, lock=True
        )
        if current is not None and current.sha256 == sha256:
            return _upload_read(current), False
        version = await self._uploads.last_version(
            kind_code=kind.code, tax_id=tax_id, period=period
        )
        upload_id = new_id()
        upload = TaxReturnUpload(
            id=upload_id,
            tenant_id=self._ctx.tenant_id,
            entity_id=entity_id,
            # Every pack's label fits the column, untruncated (test_tax_return_kinds).
            pack_code=pack_label(pack),
            kind_code=kind.code,
            tax_id=tax_id,
            period=period,
            version=version + 1,
            filename=(filename.rsplit("/", 1)[-1] or "upload")[:255],
            sha256=sha256,
            line_count=len(parsed.lines),
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        lines = [
            TaxReturnLine(
                tenant_id=self._ctx.tenant_id,
                upload_id=upload_id,
                line_no=ln.line_no,
                tax_paid=ln.tax_paid,
                invoice_number=ln.invoice_number,
                invoice_date=ln.invoice_date,
                currency=kind.currency,
                invoice_value=ln.invoice_value,
                taxable_value=ln.taxable_value,
                tax_amount=ln.tax_amount,
                cess_amount=ln.cess_amount,
                port_code=ln.port_code,
                declaration_number=ln.declaration_number,
                declaration_date=ln.declaration_date,
            )
            for ln in parsed.lines
        ]
        if current is not None:
            current.updated_by = self._ctx.actor_id
        try:
            await self._uploads.store(upload, lines, superseding=current, superseded_at=clock.now())
        except TaxReturnUploadConflictError as err:
            # Another upload of the same return and period won the race: nothing of this one
            # is kept (its savepoint rolled back); the person uploads again.
            raise ConflictError(
                TAX_RETURNS["upload_conflict"], details={"code": "upload_conflict"}
            ) from err
        await self._uploads.refresh(upload)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=upload.id,
            summary=TAX_RETURNS["uploaded"].format(
                name=kind.name, period=period, version=upload.version, count=upload.line_count
            )[:500],
        )
        await self._events.append(
            self._ctx,
            type=UPLOADED,
            subject_type=SUBJECT,
            subject_id=upload.id,
            payload={
                "label": TAX_RETURN_EVENTS[UPLOADED],
                "upload_id": str(upload.id),
                "kind_code": upload.kind_code,
                "period": upload.period,
                "version": upload.version,
                "line_count": upload.line_count,
            },
        )
        return _upload_read(upload), True

    # ================================================================ reads

    async def uploads(
        self,
        *,
        kind_code: str | None,
        period: str | None,
        entity_id: uuid.UUID | None,
        include_superseded: bool,
        cursor: str | None,
        limit: int | None,
    ) -> Page[TaxReturnUploadRead]:
        rows, next_cursor = await self._uploads.search(
            kind_code=kind_code.strip().upper() if kind_code else None,
            period=period,
            entity_id=entity_id,
            include_superseded=include_superseded,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[_upload_read(r) for r in rows], next_cursor=next_cursor)

    async def lines(
        self, upload_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> Page[TaxReturnLineRead]:
        upload = await self._uploads.get(upload_id)
        if upload is None:
            raise NotFoundError(TAX_RETURNS["upload_not_found"])
        rows, next_cursor = await self._lines.lines(upload.id, cursor=cursor, limit=limit)
        return Page(
            items=[TaxReturnLineRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    # ================================================================ check

    async def check(
        self, kind_code: str, period: str, entity_id: uuid.UUID | None
    ) -> TaxReturnCheckRead:
        """The entity's open refund claims of the period matched to the current upload's lines,
        recomputed now."""
        code = kind_code.strip().upper()
        entity = await resolve_entity(self._entities, entity_id)
        self._require_scope(entity)
        start, end = _month(period)
        pack = await self._entity_pack(entity)
        kind = pack.tax_return_kind(code) if pack is not None else None
        if kind is None:
            raise _error("tax_return_kind_unknown", kind_code=code)
        upload = await self._uploads.current_for_entity(
            entity_id=entity, kind_code=kind.code, period=period
        )
        empty = TaxReturnCheckCounts(matched=0, mismatch=0, missing_from_return=0, not_in_records=0)
        if upload is None:
            return TaxReturnCheckRead(
                kind_code=kind.code,
                period=period,
                entity_id=entity,
                tax_id=None,
                upload=None,
                counts=empty,
                rows=[],
            )
        lines = [
            TaxReturnLineRead.model_validate(r) for r in await self._lines.all_lines(upload.id)
        ]
        claims = await self._uploads.open_refund_claims(
            entity_id=entity,
            programme_code=kind.refund_programme,
            statuses=OPEN_STATUSES,
            start=start,
            end=end,
        )
        candidates = [c for c in [await self._candidate(kind, o) for o in claims] if c]
        rows, counts = match(kind, candidates, lines)
        return TaxReturnCheckRead(
            kind_code=kind.code,
            period=period,
            entity_id=entity,
            tax_id=upload.tax_id,
            upload=_upload_read(upload),
            counts=counts,
            rows=rows,
        )

    async def _candidate(self, kind: TaxReturnKind, open_claim: OpenClaim) -> ClaimCandidate | None:
        """The claim with its live declaration; None when the declaration is no longer live
        (cancelled): no refund is expected for it."""
        claim, invoice = open_claim.claim, open_claim.invoice
        if claim.customs_declaration_id is None:
            return None
        bill = await self._bills.get(claim.customs_declaration_id)
        if bill is None:
            return None
        paid = bill.facts.get(kind.tax_paid_fact) if kind.tax_paid_fact else None
        amount = bill.facts.get(kind.tax_amount_fact) if kind.tax_amount_fact else None
        return ClaimCandidate(
            claim_id=claim.id,
            declaration_id=bill.id,
            shipment_id=claim.shipment_id,
            invoice_id=invoice.id if invoice is not None else None,
            declaration_number=bill.number or None,
            declaration_date=bill.filed_on,
            port_code=bill.port_code,
            tax_paid=paid if isinstance(paid, bool) else None,
            tax_amount=_decimal(amount),
            invoice_number=invoice.ref if invoice is not None else None,
            invoice_date=invoice.issue_date if invoice is not None else None,
        )


__all__ = ["MAX_BYTES", "TaxReturnService"]
