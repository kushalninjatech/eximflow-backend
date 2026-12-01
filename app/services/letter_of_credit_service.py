"""Letters of credit from SWIFT MT700 text, and their amendments (MT707).

Accepting an amendment is always a person's decision (BUILD_PROMPT §10): an MT707 is stored as
pending with the field changes it would make, and only `accept_amendment` applies them.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.rules_constants import LCAmendmentStatus, ShipmentTerm
from app.core.tenancy import TenantContext
from app.models.letter_of_credit import (
    LCAmendment,
    LCCondition,
    LCRequiredDocument,
    LetterOfCredit,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.letter_of_credit import (
    LCAmendmentRepository,
    LCConditionRepository,
    LCRequiredDocumentRepository,
    LetterOfCreditRepository,
)
from app.rules.lc.mt700 import (
    MT700ParseError,
    ParsedAmendment,
    parse_condition_clause,
    parse_document_clause,
    parse_mt700,
    parse_mt707,
    split_clauses,
)
from app.rules.lc.terms import LCTerms
from app.schemas.letter_of_credit import (
    LCAmendmentCreate,
    LCAmendmentRead,
    LCConditionRead,
    LCCreate,
    LCRead,
    LCRequiredDocumentRead,
)
from app.schemas.pagination import Page

SUBJECT = "letter_of_credit"
_DATE_FIELDS = {"expiry_date", "latest_shipment_date"}
_DECIMAL_FIELDS = {"amount", "tolerance_plus_pct", "tolerance_minus_pct"}
_TERM_FIELDS = {"partial_shipments", "transhipment"}


def terms_of(lc: LetterOfCredit) -> LCTerms:
    """The LC terms document checks compare against."""
    return LCTerms(
        lc_number=lc.lc_number,
        currency=lc.currency,
        amount=lc.amount,
        tolerance_plus_pct=lc.tolerance_plus_pct,
        tolerance_minus_pct=lc.tolerance_minus_pct,
        issue_date=lc.issue_date,
        expiry_date=lc.expiry_date,
        latest_shipment_date=lc.latest_shipment_date,
        port_of_loading=lc.port_of_loading,
        port_of_discharge=lc.port_of_discharge,
        partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
        transhipment=ShipmentTerm(lc.transhipment) if lc.transhipment else None,
        goods_description=lc.goods_description,
        presentation_days=lc.presentation_days,
    )


def _json(value: object) -> str | int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _typed(field: str, value: str | int | None) -> object:
    if value is None:
        return None
    if field in _DATE_FIELDS:
        return date.fromisoformat(str(value))
    if field in _DECIMAL_FIELDS:
        return Decimal(str(value))
    if field in _TERM_FIELDS:
        return ShipmentTerm(str(value)).value
    return value


def amendment_changes(
    lc: LetterOfCredit, parsed: ParsedAmendment
) -> dict[str, dict[str, str | int | None]]:
    """{field: {"from": current, "to": new}} for every field the amendment really changes."""
    updates: dict[str, object] = dict(parsed.updates)
    amount = lc.amount
    if parsed.amount_increase is not None:
        amount += parsed.amount_increase
    if parsed.amount_decrease is not None:
        amount -= parsed.amount_decrease
    if amount != lc.amount:
        updates["amount"] = amount
    if "currency" in updates and updates["currency"] == lc.currency:
        del updates["currency"]
    changes: dict[str, dict[str, str | int | None]] = {}
    for field, new in sorted(updates.items()):
        old = getattr(lc, field)
        same = (
            Decimal(str(old)) == Decimal(str(new))
            if field in _DECIMAL_FIELDS and old is not None
            else _json(old) == _json(new)
        )
        if not same:
            changes[field] = {"from": _json(old), "to": _json(new)}
    return changes


class LetterOfCreditService:
    def __init__(
        self,
        ctx: TenantContext,
        lcs: LetterOfCreditRepository,
        documents: LCRequiredDocumentRepository,
        conditions: LCConditionRepository,
        amendments: LCAmendmentRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._lcs = lcs
        self._docs = documents
        self._conds = conditions
        self._amendments = amendments
        self._audit = audit
        self._events = events

    async def list_lcs(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[LCRead]:
        rows, next_cursor = await self._lcs.search(
            shipment_id=shipment_id, status=status, cursor=cursor, limit=limit
        )
        return Page(items=[LCRead.model_validate(r) for r in rows], next_cursor=next_cursor)

    async def get(self, lc_id: uuid.UUID) -> LCRead:
        return await self._read(await self.require(lc_id))

    async def terms(self, lc_id: uuid.UUID) -> LCTerms:
        return terms_of(await self.require(lc_id))

    async def create(self, data: LCCreate) -> LCRead:
        try:
            parsed = parse_mt700(data.mt700)
        except MT700ParseError as exc:
            raise UnprocessableError(
                copy.LETTERS_OF_CREDIT["unreadable"].format(reason=exc)
            ) from exc
        if await self._lcs.get_by_number(parsed.lc_number) is not None:
            raise ConflictError(
                copy.LETTERS_OF_CREDIT["number_taken"].format(number=parsed.lc_number),
                details={"lc_number": parsed.lc_number},
            )
        fields = parsed.model_dump(exclude={"tags", "documents", "conditions", "warnings"})
        lc = await self._lcs.add(
            LetterOfCredit(
                tenant_id=self._ctx.tenant_id,
                shipment_id=data.shipment_id,
                sales_order_id=data.sales_order_id,
                status=data.status,
                raw_text=data.mt700,
                tags=parsed.tags,
                parse_warnings=parsed.warnings,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{
                    **fields,
                    "partial_shipments": _json(parsed.partial_shipments)
                    if parsed.partial_shipments
                    else None,
                    "transhipment": _json(parsed.transhipment) if parsed.transhipment else None,
                },
            )
        )
        await self._write_clauses(
            lc,
            documents=parsed.documents_required_text,
            conditions=parsed.additional_conditions_text,
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=f"Added LC {lc.lc_number} ({lc.currency} {lc.amount:f})",
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.received",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_number": lc.lc_number,
                "shipment_id": str(lc.shipment_id) if lc.shipment_id else None,
                "risky_clauses": sum(d.is_risky for d in parsed.documents)
                + sum(c.is_risky for c in parsed.conditions),
            },
        )
        return await self._read(lc)

    # ------------------------------------------------------------ amendments

    async def list_amendments(self, lc_id: uuid.UUID) -> list[LCAmendmentRead]:
        await self.require(lc_id)
        return [LCAmendmentRead.model_validate(a) for a in await self._amendments.for_lc(lc_id)]

    async def add_amendment(self, lc_id: uuid.UUID, data: LCAmendmentCreate) -> LCAmendmentRead:
        lc = await self.require(lc_id, lock=True)
        try:
            parsed = parse_mt707(data.mt707)
        except MT700ParseError as exc:
            raise UnprocessableError(
                copy.LETTERS_OF_CREDIT["unreadable"].format(reason=exc)
            ) from exc
        changes = amendment_changes(lc, parsed)
        if not changes and not parsed.unsupported:
            raise UnprocessableError(copy.LETTERS_OF_CREDIT["amendment_empty"])
        existing = {a.amendment_no for a in await self._amendments.for_lc(lc.id)}
        number = parsed.number or (max(existing, default=0) + 1)
        if number in existing:
            raise ConflictError(
                f"Amendment {number} for this LC is already recorded.",
                details={"amendment_no": number},
            )
        amendment = await self._amendments.add(
            LCAmendment(
                tenant_id=self._ctx.tenant_id,
                lc_id=lc.id,
                amendment_no=number,
                date_of_amendment=parsed.date_of_amendment,
                raw_text=data.mt707,
                changes=changes,
                unsupported_tags=parsed.unsupported,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        lc.amendment_count += 1
        await self._lcs.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=f"LC {lc.lc_number}: amendment {number} received",
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.amendment_received",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"amendment_no": number, "fields": sorted(changes)},
        )
        return LCAmendmentRead.model_validate(amendment)

    async def accept_amendment(
        self, lc_id: uuid.UUID, amendment_id: uuid.UUID, note: str | None
    ) -> LCAmendmentRead:
        lc = await self.require(lc_id, lock=True)
        amendment = await self._pending_amendment(lc, amendment_id)
        for field, change in amendment.changes.items():
            setattr(lc, field, _typed(field, change["to"]))
        if {"documents_required_text", "additional_conditions_text"} & set(amendment.changes):
            await self._write_clauses(
                lc,
                documents=lc.documents_required_text,
                conditions=lc.additional_conditions_text,
            )
        lc.version += 1
        lc.updated_by = self._ctx.actor_id
        return await self._decide(lc, amendment, LCAmendmentStatus.ACCEPTED, note)

    async def reject_amendment(
        self, lc_id: uuid.UUID, amendment_id: uuid.UUID, note: str | None
    ) -> LCAmendmentRead:
        lc = await self.require(lc_id, lock=True)
        amendment = await self._pending_amendment(lc, amendment_id)
        return await self._decide(lc, amendment, LCAmendmentStatus.REJECTED, note)

    # ------------------------------------------------------------ helpers

    async def require(self, lc_id: uuid.UUID, *, lock: bool = False) -> LetterOfCredit:
        lc = await (self._lcs.get_for_update(lc_id) if lock else self._lcs.get(lc_id))
        if lc is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["not_found"], context={"lc_id": str(lc_id)})
        return lc

    async def _pending_amendment(self, lc: LetterOfCredit, amendment_id: uuid.UUID) -> LCAmendment:
        amendment = await self._amendments.get_for_update(amendment_id)
        if amendment is None or amendment.lc_id != lc.id:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["amendment_not_found"])
        if amendment.status != LCAmendmentStatus.PENDING:
            raise ConflictError(
                copy.LETTERS_OF_CREDIT["amendment_decided"], details={"status": amendment.status}
            )
        return amendment

    async def _decide(
        self,
        lc: LetterOfCredit,
        amendment: LCAmendment,
        status: LCAmendmentStatus,
        note: str | None,
    ) -> LCAmendmentRead:
        amendment.status = status
        amendment.decided_by = self._ctx.actor_id
        amendment.decided_at = clock.now()
        amendment.decision_note = note
        amendment.updated_by = self._ctx.actor_id
        await self._amendments.flush()
        accepted = status is LCAmendmentStatus.ACCEPTED
        await self._audit.record(
            self._ctx,
            action=AuditAction.APPROVE if accepted else AuditAction.REJECT,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=f"LC {lc.lc_number}: amendment {amendment.amendment_no} {status.value}",
            changes=amendment.changes if accepted else None,
        )
        await self._events.append(
            self._ctx,
            type=f"letter_of_credit.amendment_{status.value}",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"amendment_no": amendment.amendment_no},
        )
        return LCAmendmentRead.model_validate(amendment)

    async def _write_clauses(
        self, lc: LetterOfCredit, *, documents: str | None, conditions: str | None
    ) -> None:
        await self._docs.replace(
            lc.id,
            [
                LCRequiredDocument(
                    tenant_id=self._ctx.tenant_id,
                    lc_id=lc.id,
                    **parse_document_clause(i, clause).model_dump(mode="json"),
                )
                for i, clause in enumerate(split_clauses(documents), start=1)
            ],
        )
        await self._conds.replace(
            lc.id,
            [
                LCCondition(
                    tenant_id=self._ctx.tenant_id,
                    lc_id=lc.id,
                    **parse_condition_clause(i, clause).model_dump(mode="json"),
                )
                for i, clause in enumerate(split_clauses(conditions), start=1)
            ],
        )

    async def _read(self, lc: LetterOfCredit) -> LCRead:
        await self._lcs.refresh(lc)
        read = LCRead.model_validate(lc)
        return read.model_copy(
            update={
                "documents": [
                    LCRequiredDocumentRead.model_validate(d) for d in await self._docs.for_lc(lc.id)
                ],
                "conditions": [
                    LCConditionRead.model_validate(c) for c in await self._conds.for_lc(lc.id)
                ],
            }
        )
