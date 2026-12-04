"""Letters of credit from SWIFT MT700 text, and their amendments (MT707).

Accepting an amendment is always a person's decision (BUILD_PROMPT §10): an MT707 is stored as
pending with the field changes it would make, and only `accept_amendment` applies them.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from app.core import clock, copy
from app.core.bank_constants import DRAWN_STATUSES, BankSubmissionStatus, LCLinkType
from app.core.constants import AuditAction, PartyRole, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.order_constants import PurchaseOrderStatus
from app.core.permissions import Permission
from app.core.rules_constants import (
    LC_ENDED_STATUSES,
    LCAmendmentStatus,
    LCRole,
    LCStatus,
    ShipmentTerm,
)
from app.core.sell_constants import TermsSheetStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.letter_of_credit import (
    LCAmendment,
    LCCondition,
    LCLink,
    LCRequiredDocument,
    LCScrutinyItem,
    LetterOfCredit,
)
from app.models.orders import PurchaseOrder
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import Dependents
from app.repositories.letter_of_credit import (
    DrawnTotals,
    LCAmendmentRepository,
    LCConditionRepository,
    LCLinkRepository,
    LCRequiredDocumentRepository,
    LCScrutinyRepository,
    LCTradeRepository,
    LetterOfCreditRepository,
)
from app.rules.lc import lifecycle
from app.rules.lc import scrutiny as scrutiny_rules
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
from app.rules.lc.utilisation import Utilisation, days_until, utilisation
from app.schemas.lc_terms_sheet import DeviationRead, TermsSheetRef
from app.schemas.letter_of_credit import (
    TERM_FIELDS,
    DrawingRead,
    LCAmendmentCreate,
    LCAmendmentRead,
    LCConditionRead,
    LCCreate,
    LCLinkCreate,
    LCLinkRead,
    LCOpening,
    LCRead,
    LCRequiredDocumentRead,
    LCTransitionIn,
    LCUpdate,
    ScrutinyItemRead,
    ScrutinyRead,
    ScrutinySummary,
    ScrutinyUpdate,
    UtilisationRead,
)
from app.schemas.pagination import Page
from app.schemas.shipment import ShipmentUpdate
from app.services.lc_terms_check import TermsSheetChecker
from app.services.record_support import ensure_no_dependents, jsonable
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import DetailsUpdated

SUBJECT = "letter_of_credit"
_CLAUSE_FIELDS = {"documents_required_text", "additional_conditions_text"}


class ShipmentLCLink(Protocol):
    """Sets or clears a shipment's own `lc_id` through the `ShipmentCoordinator` (ADR 0099 §5)."""

    async def set_lc(self, shipment_id: uuid.UUID, lc_id: uuid.UUID | None) -> None: ...


_DATE_FIELDS = {"expiry_date", "latest_shipment_date"}
_DECIMAL_FIELDS = {"amount", "tolerance_plus_pct", "tolerance_minus_pct"}
_TERM_FIELDS = {"partial_shipments", "transhipment"}


def terms_of(lc: LetterOfCredit) -> LCTerms:
    """The LC terms document checks compare against."""
    return LCTerms(
        lc_number=lc.lc_number or "",  # #349: an import LC application has no number yet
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
        *,
        links: LCLinkRepository | None = None,
        scrutiny: LCScrutinyRepository | None = None,
        trade: LCTradeRepository | None = None,
        shipments: ShipmentLCLink | None = None,
        terms_sheets: TermsSheetChecker | None = None,
    ) -> None:
        self._ctx = ctx
        self._lcs = lcs
        self._docs = documents
        self._conds = conditions
        self._amendments = amendments
        self._audit = audit
        self._events = events
        # ADR 0099 features (the API wires them; the document check only reads terms).
        self._links = links
        self._scrutiny = scrutiny
        self._trade = trade
        self._shipments = shipments
        # Deviations from the terms sheet we sent the buyer, flagged in scrutiny (ADR 0137).
        self._terms_sheets = terms_sheets
        # #349: the member's permissions (ADR 0397 §6); None for internal callers (no checks).
        self._permissions: frozenset[Permission] | None = None

    async def list_lcs(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        role: LCRole | None = None,
    ) -> Page[LCRead]:
        rows, next_cursor = await self._lcs.search(
            shipment_id=shipment_id,
            status=status,
            cursor=cursor,
            limit=limit,
            roles=self._listed_roles(role),
        )
        return Page(items=await self._enrich(rows), next_cursor=next_cursor)

    async def get(self, lc_id: uuid.UUID) -> LCRead:
        return await self._read(await self.require(lc_id), detail=True)

    async def terms(self, lc_id: uuid.UUID) -> LCTerms:
        return terms_of(await self.require(lc_id))

    async def create(self, data: LCCreate, *, opening: LCOpening | None = None) -> LCRead:
        """`opening`: an LC that was in use before the workspace started (an open-balance
        import, ADR 0114 §4): what was drawn and settled on it before, then the legal lifecycle
        moves to its status, each audited."""
        if data.role is LCRole.APPLICANT:  # --- #349 import lc
            return await self._create_from_body(data)
        self._ensure_allowed(LCRole.BENEFICIARY, write=True)
        fields, raw, tags, warnings, risky = (
            self._from_mt700(data.mt700) if data.mt700 is not None else self._from_terms(data)
        )
        if await self._lcs.get_by_number(fields["lc_number"]) is not None:
            raise ConflictError(
                copy.LETTERS_OF_CREDIT["number_taken"].format(number=fields["lc_number"]),
                details={"lc_number": fields["lc_number"]},
            )
        if raw is None:
            _check_dates(fields)
        drawn = opening.drawn if opening is not None else Decimal(0)
        settled = opening.settled if opening is not None else Decimal(0)
        if opening is not None:
            maximum = utilisation(
                amount=fields["amount"],
                currency=fields["currency"],
                tolerance_plus_pct=fields.get("tolerance_plus_pct") or Decimal(0),
                tolerance_minus_pct=fields.get("tolerance_minus_pct") or Decimal(0),
                partial_shipments=None,
                drawn=Decimal(0),
                settled=Decimal(0),
            ).maximum
            if drawn > maximum:
                raise UnprocessableError(
                    copy.OPENING_BALANCES["lc_drawn_above_maximum"].format(
                        drawn=f"{fields['currency']} {drawn:,f}",
                        maximum=f"{fields['currency']} {maximum:,f}",
                    ),
                    details={"code": "lc_drawn_above_maximum"},
                )
        lc = await self._lcs.add(
            LetterOfCredit(
                tenant_id=self._ctx.tenant_id,
                shipment_id=data.shipment_id,
                sales_order_id=data.sales_order_id,
                opening_drawn_amount=drawn,
                opening_settled_amount=settled,
                status=data.status,
                raw_text=raw,
                tags=tags,
                parse_warnings=warnings,
                status_changed_at=clock.now(),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **fields,
            )
        )
        await self._write_clauses(
            lc,
            documents=lc.documents_required_text,
            conditions=lc.additional_conditions_text,
        )
        risky += sum(d.is_risky for d in await self._docs.for_lc(lc.id))
        risky += sum(c.is_risky for c in await self._conds.for_lc(lc.id))
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=f"Added LC {lc.lc_number} ({lc.currency} {lc.amount:f})"
            + (" as an opening balance" if opening is not None else ""),
            changes=(
                {
                    "opening_drawn_amount": {"from": None, "to": format(drawn, "f")},
                    "opening_settled_amount": {"from": None, "to": format(settled, "f")},
                }
                if opening is not None
                else None
            ),
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.received",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_number": lc.lc_number,
                "shipment_id": str(lc.shipment_id) if lc.shipment_id else None,
                "source": "mt700" if raw is not None else "manual",
                "risky_clauses": risky,
            },
        )
        if self._links is not None:
            for link_type, target in (
                (LCLinkType.SALES_ORDER, data.sales_order_id),
                (LCLinkType.SHIPMENT, data.shipment_id),
            ):
                if target is not None:
                    await self._link(lc, link_type, target)
        if opening is not None and opening.status.value != lc.status:
            await self._lcs.refresh(lc)
            return await self.transition(
                lc.id,
                LCTransitionIn(to=opening.status, reason=opening.reason),
                expected_version=lc.version,
            )
        return await self._read(lc)

    def _from_mt700(
        self, text: str
    ) -> tuple[dict[str, Any], str | None, dict[str, Any], list[str], int]:
        try:
            parsed = parse_mt700(text)
        except MT700ParseError as exc:
            raise UnprocessableError(
                copy.LETTERS_OF_CREDIT["unreadable"].format(reason=exc)
            ) from exc
        fields = parsed.model_dump(exclude={"tags", "documents", "conditions", "warnings"})
        fields["partial_shipments"] = (
            _json(parsed.partial_shipments) if parsed.partial_shipments else None
        )
        fields["transhipment"] = _json(parsed.transhipment) if parsed.transhipment else None
        return fields, text, parsed.tags, parsed.warnings, 0

    @staticmethod
    def _from_terms(
        data: LCCreate,
    ) -> tuple[dict[str, Any], str | None, dict[str, Any], list[str], int]:
        fields = {f: getattr(data, f) for f in TERM_FIELDS if getattr(data, f) is not None}
        for term in ("partial_shipments", "transhipment"):
            if term in fields:
                fields[term] = ShipmentTerm(fields[term]).value
        return fields, None, {}, [], 0

    # ------------------------------------------------------------ edits and lifecycle (ADR 0099)

    async def update(self, lc_id: uuid.UUID, data: LCUpdate, *, expected_version: int) -> LCRead:
        lc = await self.require(lc_id, lock=True)
        _ensure_open(lc)
        ensure_version(expected_version, lc.version)
        changes = {f: getattr(data, f) for f in TERM_FIELDS if f in data.model_fields_set}
        for term in ("partial_shipments", "transhipment"):
            if changes.get(term) is not None:
                changes[term] = ShipmentTerm(changes[term]).value
        if "lc_number" in changes and changes["lc_number"] != lc.lc_number:
            other = await self._lcs.get_by_number(changes["lc_number"])
            if other is not None and other.id != lc.id:
                raise ConflictError(
                    copy.LETTERS_OF_CREDIT["number_taken"].format(number=changes["lc_number"]),
                    details={"lc_number": changes["lc_number"]},
                )
        _check_dates({**{f: getattr(lc, f) for f in TERM_FIELDS}, **changes})
        before = {f: jsonable(getattr(lc, f)) for f in changes}
        for field, value in changes.items():
            setattr(lc, field, value)
        after = {f: jsonable(getattr(lc, f)) for f in changes}
        diff = changes_between(before, after)
        if diff:
            if _CLAUSE_FIELDS & set(diff):
                await self._write_clauses(
                    lc,
                    documents=lc.documents_required_text,
                    conditions=lc.additional_conditions_text,
                )
            lc.version += 1
            lc.updated_by = self._ctx.actor_id
            await self._lcs.flush()
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=lc.id,
                summary=copy.LC_LIFECYCLE["updated"].format(number=_number(lc)),
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="letter_of_credit.updated",
                subject_type=SUBJECT,
                subject_id=lc.id,
                payload={"lc_number": lc.lc_number, "fields": sorted(diff)},
            )
        return await self._read(lc, detail=True)

    async def transition(
        self, lc_id: uuid.UUID, data: LCTransitionIn, *, expected_version: int
    ) -> LCRead:
        lc = await self.require(lc_id, lock=True)
        ensure_version(expected_version, lc.version)
        live, open_ = await self._need_trade().drawing_counts(lc.id)
        current = LCStatus(lc.status)
        role = LCRole(lc.role)
        if role is LCRole.APPLICANT and data.to is LCStatus.APPLIED:
            # #349: submitting an application is an approval (ImportLCService), never a move.
            raise ConflictError(
                copy.LC_LIFECYCLE["approval_required"], details={"code": "approval_required"}
            )
        try:
            lifecycle.check_transition(
                current,
                data.to,
                reason=data.reason,
                expiry_date=lc.expiry_date,
                today=clock.now().date(),
                drawings=lifecycle.LCDrawingCounts(live=live, open=open_),
                role=role,
                lc_number=lc.lc_number,
                issue_date=lc.issue_date,
            )
        except lifecycle.LCTransitionError as exc:
            if exc.code == "has_drawings":
                refs = await self._need_trade().live_drawing_refs(lc.id)
                ensure_no_dependents(
                    [Dependents(SubjectType.BANK_SUBMISSION, len(refs), refs[:5])],
                    message=copy.LC_LIFECYCLE["has_drawings"],
                )
            raise ConflictError(
                copy.LC_LIFECYCLE[exc.code].format(
                    status=copy.LC_STATUS_LABELS.get(current.value, current.value),
                    to=copy.LC_STATUS_LABELS.get(data.to.value, data.to.value),
                ),
                details={"code": exc.code, "from": current.value, "to": data.to.value},
            ) from exc
        lc.status = data.to.value
        lc.status_reason = data.reason
        lc.status_changed_at = clock.now()
        lc.version += 1
        lc.updated_by = self._ctx.actor_id
        await self._lcs.flush()
        label = copy.LC_STATUS_LABELS.get(data.to.value, data.to.value)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["moved"].format(number=_number(lc), status=label)
            + (f": {data.reason}" if data.reason else ""),
            changes={"status": {"from": current.value, "to": data.to.value}},
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.status_changed",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_number": lc.lc_number,
                "from": current.value,
                "to": data.to.value,
                **({"reason": data.reason} if data.reason else {}),
            },
        )
        return await self._read(lc, detail=True)

    # ------------------------------------------------------------ scrutiny (LC-03c)

    async def scrutiny(self, lc_id: uuid.UUID) -> ScrutinyRead:
        return await self._scrutiny_read(await self.require(lc_id))

    async def put_scrutiny(
        self, lc_id: uuid.UUID, data: ScrutinyUpdate, *, expected_version: int
    ) -> ScrutinyRead:
        repo = self._need(self._scrutiny)
        lc = await self.require(lc_id, lock=True)
        _ensure_open(lc)
        ensure_version(expected_version, lc.scrutiny_version)
        clauses = {c.key: c for c in await self._clauses(lc)}
        keys = [i.clause_key.upper() for i in data.items]
        unknown = sorted({k for k in keys if k not in clauses})
        if unknown:
            raise UnprocessableError(
                copy.LC_LIFECYCLE["clause_unknown"].format(keys=", ".join(unknown)),
                details={"code": "clause_unknown", "clause_keys": unknown},
            )
        if len(set(keys)) != len(keys):
            raise UnprocessableError(
                copy.LC_LIFECYCLE["clause_twice"], details={"code": "clause_twice"}
            )
        for item in data.items:
            if item.decision.value == "amend" and not (item.proposed_text or item.comment):
                raise UnprocessableError(
                    copy.LC_LIFECYCLE["amend_needs_wording"],
                    details={"code": "amend_needs_wording", "clause_key": item.clause_key},
                )
            if item.decision.value == "accept_risk" and not item.comment:
                raise UnprocessableError(
                    copy.LC_LIFECYCLE["risk_needs_comment"],
                    details={"code": "risk_needs_comment", "clause_key": item.clause_key},
                )
        previous = {r.clause_key: r for r in await repo.for_lc(lc.id)}
        rows: list[LCScrutinyItem] = []
        for key, item in zip(keys, data.items, strict=True):
            old = previous.get(key)
            same = (
                old is not None
                and old.decision == item.decision.value
                and old.comment == item.comment
                and old.proposed_text == item.proposed_text
                and old.clause_text == clauses[key].text
            )
            rows.append(
                LCScrutinyItem(
                    tenant_id=self._ctx.tenant_id,
                    lc_id=lc.id,
                    clause_key=key,
                    decision=item.decision.value,
                    comment=item.comment,
                    proposed_text=item.proposed_text,
                    clause_text=clauses[key].text,
                    # An unchanged decision keeps who made it and when.
                    created_by=old.created_by if same and old else self._ctx.actor_id,
                    updated_by=old.updated_by if same and old else self._ctx.actor_id,
                    created_at=old.created_at if same and old else clock.now(),
                    updated_at=old.updated_at if same and old else clock.now(),
                )
            )
        before = {k: r.decision for k, r in previous.items()}
        after = {r.clause_key: r.decision for r in rows}
        await repo.replace(lc.id, rows)
        lc.scrutiny_version += 1
        lc.updated_by = self._ctx.actor_id
        await self._lcs.flush()
        diff = changes_between(
            {f"scrutiny.{k}": v for k, v in before.items()},
            {f"scrutiny.{k}": v for k, v in after.items()},
        )
        counts = {
            d: sum(1 for v in after.values() if v == d) for d in ("ok", "amend", "accept_risk")
        }
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["scrutiny_saved"].format(number=_number(lc), **counts),
            changes=diff or None,
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.scrutiny_saved",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"lc_number": lc.lc_number, **counts},
        )
        return await self._scrutiny_read(lc)

    # ------------------------------------------------------------ links (LC-06)

    async def add_link(self, lc_id: uuid.UUID, data: LCLinkCreate) -> LCLinkRead:
        lc = await self.require(lc_id, lock=True)
        _ensure_open(lc)
        if lc.role == LCRole.APPLICANT:  # #349: import LCs link their PO only (ADR 0397 §8)
            raise UnprocessableError(
                copy.LC_LIFECYCLE["link_not_for_applicant"],
                details={"code": "link_not_for_applicant"},
            )
        link = await self._link(lc, data.subject_type, data.subject_id)
        refs = await self._refs([link])
        return _link_read(link, refs)

    async def remove_link(self, lc_id: uuid.UUID, link_id: uuid.UUID) -> None:
        links = self._need(self._links)
        lc = await self.require(lc_id, lock=True)
        _ensure_open(lc)
        link = await links.live_link(lc.id, link_id)
        if link is None:
            raise NotFoundError(copy.LC_LIFECYCLE["link_not_found"])
        if link.shipment_id is not None:
            refs = await self._need_trade().drawings_covering(lc.id, link.shipment_id)
            if refs:
                ensure_no_dependents(
                    [Dependents(SubjectType.BANK_SUBMISSION, len(refs), refs[:5])],
                    message=copy.LC_LIFECYCLE["link_in_use"],
                )
        link.archived_at = clock.now()
        link.updated_by = self._ctx.actor_id
        await links.flush()
        if link.shipment_id is not None and self._shipments is not None:
            shipment = await self._need_trade().shipment(link.shipment_id)
            if shipment is not None and shipment.lc_id == lc.id:
                await self._shipments.set_lc(shipment.id, None)
        target = link.sales_order_id or link.shipment_id
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["unlinked"].format(
                number=_number(lc), kind=copy.SUBJECT_LABELS[link.link_type].lower()
            ),
            changes={f"links.{link.link_type}": {"from": str(target), "to": None}},
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.unlinked",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"link_type": link.link_type, "subject_id": str(target)},
        )

    async def _link(self, lc: LetterOfCredit, link_type: LCLinkType, target: uuid.UUID) -> LCLink:
        links = self._need(self._links)
        trade = self._need_trade()
        if link_type is LCLinkType.SALES_ORDER:
            found = target in await trade.sales_order_refs([target])
        else:
            found = target in await trade.shipment_refs([target])
        if not found:
            raise UnprocessableError(
                copy.LC_LIFECYCLE["link_target_not_found"],
                details={"code": "link_target_not_found", "subject_type": link_type.value},
            )
        if await links.find_live(lc.id, link_type.value, target) is not None:
            raise ConflictError(copy.LC_LIFECYCLE["link_exists"], details={"code": "link_exists"})
        link = await links.add(
            LCLink(
                tenant_id=self._ctx.tenant_id,
                lc_id=lc.id,
                link_type=link_type.value,
                sales_order_id=target if link_type is LCLinkType.SALES_ORDER else None,
                shipment_id=target if link_type is LCLinkType.SHIPMENT else None,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if link_type is LCLinkType.SHIPMENT and self._shipments is not None:
            shipment = await trade.shipment(target)
            if shipment is not None and shipment.lc_id is None:
                await self._shipments.set_lc(target, lc.id)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["linked"].format(
                number=_number(lc), kind=copy.SUBJECT_LABELS[link_type.value].lower()
            ),
            changes={f"links.{link_type.value}": {"from": None, "to": str(target)}},
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.linked",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"link_type": link_type.value, "subject_id": str(target)},
        )
        return link

    # ------------------------------------------------------------ utilisation (LC-03e)

    async def utilisation(self, lc_id: uuid.UUID) -> UtilisationRead:
        lc = await self.require(lc_id)
        trade = self._need_trade()
        drawings = await trade.drawings(lc.id)
        totals = (await trade.totals([lc.id])).get(lc.id, DrawnTotals())
        u = _utilisation(lc, totals)
        today = clock.now().date()
        links = await self._links_of([lc])
        return UtilisationRead(
            lc_id=lc.id,
            lc_number=lc.lc_number,
            status=LCStatus(lc.status),
            currency=lc.currency,
            amount=lc.amount,
            tolerance_plus_pct=lc.tolerance_plus_pct,
            tolerance_minus_pct=lc.tolerance_minus_pct,
            maximum_amount=u.maximum,
            minimum_full_drawing=u.minimum_full,
            drawn_amount=u.drawn,
            settled_amount=u.settled,
            opening_drawn_amount=lc.opening_drawn_amount,
            opening_settled_amount=lc.opening_settled_amount,
            balance=u.balance,
            utilised_pct=u.utilised_pct,
            partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
            expiry_date=lc.expiry_date,
            latest_shipment_date=lc.latest_shipment_date,
            presentation_days=lc.presentation_days,
            days_to_expiry=(lc.expiry_date - today).days,
            days_to_latest_shipment=days_until(lc.latest_shipment_date, today),
            drawings=[
                DrawingRead(
                    id=d.id,
                    ref=d.ref,
                    route=d.route,
                    status=d.status,
                    currency=d.currency,
                    amount=d.amount,
                    counts_as_drawn=d.status in {s.value for s in DRAWN_STATUSES},
                    submitted_on=d.submitted_on,
                    acceptance_date=d.acceptance_date,
                    maturity_date=d.maturity_date,
                    settled_on=d.settled_on,
                    settled_amount=d.settled_amount
                    if d.settled_amount is not None
                    else (d.amount if d.status == BankSubmissionStatus.SETTLED.value else None),
                )
                for d in drawings
            ],
            links=links.get(lc.id, []),
        )

    # ------------------------------------------------------------ amendments

    async def list_amendments(self, lc_id: uuid.UUID) -> list[LCAmendmentRead]:
        await self.require(lc_id)
        return [LCAmendmentRead.model_validate(a) for a in await self._amendments.for_lc(lc_id)]

    async def add_amendment(self, lc_id: uuid.UUID, data: LCAmendmentCreate) -> LCAmendmentRead:
        lc = await self.require(lc_id, lock=True)
        _ensure_open(lc)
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
            summary=f"LC {_number(lc)}: amendment {number} received",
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
        _ensure_open(lc)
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
        _ensure_open(lc)
        amendment = await self._pending_amendment(lc, amendment_id)
        return await self._decide(lc, amendment, LCAmendmentStatus.REJECTED, note)

    # ------------------------------------------------------------ helpers

    async def require(self, lc_id: uuid.UUID, *, lock: bool = False) -> LetterOfCredit:
        lc = await (self._lcs.locked(lc_id) if lock else self._lcs.get(lc_id))
        if lc is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["not_found"], context={"lc_id": str(lc_id)})
        # #349: reading needs the role's read permissions, a locked (write) load its write one.
        self._ensure_allowed(LCRole(lc.role), write=lock)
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
            summary=f"LC {_number(lc)}: amendment {amendment.amendment_no} {status.value}",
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

    async def _read(self, lc: LetterOfCredit, *, detail: bool = False) -> LCRead:
        await self._lcs.refresh(lc)
        read = (await self._enrich([lc]))[0]
        update: dict[str, Any] = {
            "documents": [
                LCRequiredDocumentRead.model_validate(d) for d in await self._docs.for_lc(lc.id)
            ],
            "conditions": [
                LCConditionRead.model_validate(c) for c in await self._conds.for_lc(lc.id)
            ],
        }
        if detail and self._trade is not None:
            live, open_ = await self._trade.drawing_counts(lc.id)
            update["transitions"] = lifecycle.allowed_targets(
                LCStatus(lc.status),
                expiry_date=lc.expiry_date,
                today=clock.now().date(),
                drawings=lifecycle.LCDrawingCounts(live=live, open=open_),
                role=LCRole(lc.role),
                lc_number=lc.lc_number,
                issue_date=lc.issue_date,
            )
        return read.model_copy(update=update)

    async def _enrich(self, rows: list[LetterOfCredit]) -> list[LCRead]:
        """Register rows (LC-01): utilised, balance, countdowns and links, one query each."""
        totals = await self._trade.totals([r.id for r in rows]) if self._trade else {}
        links = await self._links_of(rows) if self._links and self._trade else {}
        po_refs, party_names = await self._applicant_refs(rows)
        today = clock.now().date()
        out: list[LCRead] = []
        for lc in rows:
            read = LCRead.model_validate(lc)
            update: dict[str, Any] = {
                "source": "mt700" if lc.raw_text is not None else "manual",
                "days_to_expiry": (lc.expiry_date - today).days,
                "days_to_latest_shipment": days_until(lc.latest_shipment_date, today),
                "links": links.get(lc.id, []),
                # #349 import lc
                "purchase_order_ref": po_refs.get(lc.purchase_order_id)
                if lc.purchase_order_id
                else None,
                "beneficiary_party_name": party_names.get(lc.beneficiary_party_id)
                if lc.beneficiary_party_id
                else None,
            }
            if self._trade is not None:
                u = _utilisation(lc, totals.get(lc.id, DrawnTotals()))
                update["utilised_amount"] = u.drawn
                update["balance"] = u.balance
            out.append(read.model_copy(update=update))
        return out

    async def _links_of(self, rows: list[LetterOfCredit]) -> dict[uuid.UUID, list[LCLinkRead]]:
        links_repo, trade = self._need(self._links), self._need_trade()
        ids = [r.id for r in rows]
        live = await links_repo.live_for(ids)
        naming = await trade.shipments_naming(ids)
        refs = await self._refs([link for group in live.values() for link in group])
        out: dict[uuid.UUID, list[LCLinkRead]] = {}
        for lc_id in ids:
            reads = [_link_read(link, refs) for link in live.get(lc_id, [])]
            linked = {r.subject_id for r in reads}
            reads += [
                LCLinkRead(
                    id=None,
                    subject_type=LCLinkType.SHIPMENT,
                    subject_id=s.id,
                    ref=s.ref,
                    created_at=None,
                )
                for s in naming.get(lc_id, [])
                if s.id not in linked
            ]
            out[lc_id] = reads
        return out

    async def _refs(self, links: list[LCLink]) -> dict[uuid.UUID, str]:
        trade = self._need_trade()
        orders = [link.sales_order_id for link in links if link.sales_order_id is not None]
        shipments = [link.shipment_id for link in links if link.shipment_id is not None]
        return {**await trade.sales_order_refs(orders), **await trade.shipment_refs(shipments)}

    async def _clauses(self, lc: LetterOfCredit) -> list[scrutiny_rules.Clause]:
        terms = scrutiny_rules.ScrutinyTerms(
            **{
                f: getattr(lc, f)
                for f in (
                    "lc_number",
                    "currency",
                    "amount",
                    "expiry_date",
                    "tolerance_plus_pct",
                    "tolerance_minus_pct",
                    "additional_amounts",
                    "expiry_place",
                    "applicable_rules",
                    "available_with_by",
                    "draft_terms",
                    "partial_shipments_text",
                    "transhipment_text",
                    "place_of_receipt",
                    "port_of_loading",
                    "port_of_discharge",
                    "final_destination",
                    "latest_shipment_date",
                    "shipment_period",
                    "goods_description",
                    "presentation_days",
                    "presentation_text",
                    "confirmation",
                    "charges",
                )
            },
            partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
            transhipment=ShipmentTerm(lc.transhipment) if lc.transhipment else None,
            documents=tuple(
                scrutiny_rules.ClauseSource(d.position, d.raw_clause, d.is_risky)
                for d in await self._docs.for_lc(lc.id)
            ),
            conditions=tuple(
                scrutiny_rules.ClauseSource(c.position, c.raw_clause, c.is_risky)
                for c in await self._conds.for_lc(lc.id)
            ),
        )
        return scrutiny_rules.clauses(terms, today=clock.now().date())

    async def _scrutiny_read(self, lc: LetterOfCredit) -> ScrutinyRead:
        repo = self._need(self._scrutiny)
        await self._lcs.refresh(lc)
        decided = {r.clause_key: r for r in await repo.for_lc(lc.id)}
        items: list[ScrutinyItemRead] = []
        for clause in await self._clauses(lc):
            row = decided.get(clause.key)
            stale = row is not None and row.clause_text != clause.text
            items.append(
                ScrutinyItemRead(
                    clause_key=clause.key,
                    tag=clause.tag,
                    label=clause.label,
                    text=clause.text,
                    flags=list(clause.flags),
                    flag_labels=[copy.LC_SCRUTINY_FLAGS.get(f, f) for f in clause.flags],
                    decision=row.decision if row else None,
                    comment=row.comment if row else None,
                    proposed_text=row.proposed_text if row else None,
                    decided_by=row.updated_by if row else None,
                    decided_at=row.updated_at if row else None,
                    stale=stale,
                )
            )
        terms_sheet, other = await self._flag_deviations(lc, items)
        counted = [i for i in items if i.decision is not None and not i.stale]
        summary = ScrutinySummary(
            total=len(items),
            ok=sum(1 for i in counted if i.decision == "ok"),
            amend=sum(1 for i in counted if i.decision == "amend"),
            accept_risk=sum(1 for i in counted if i.decision == "accept_risk"),
            pending=len(items) - len(counted),
            stale=sum(1 for i in items if i.stale),
            deviations=sum(len(i.deviations) for i in items) + len(other),
        )
        return ScrutinyRead(
            lc_id=lc.id,
            version=lc.scrutiny_version,
            complete=bool(items) and summary.pending == 0,
            summary=summary,
            items=items,
            terms_sheet=terms_sheet,
            other_deviations=other,
        )

    async def _flag_deviations(
        self, lc: LetterOfCredit, items: list[ScrutinyItemRead]
    ) -> tuple[TermsSheetRef | None, list[DeviationRead]]:
        """Flag each clause that grants less than the terms sheet asked for (ADR 0137)."""
        if self._terms_sheets is None:
            return None, []
        check = await self._terms_sheets.check(lc)
        if check is None:
            return None, []
        by_key = {i.clause_key: i for i in items}
        other: list[DeviationRead] = []
        for deviation in check.deviations:
            item = by_key.get(deviation.clause_key)
            if item is None:
                other.append(deviation)
                continue
            flag = (
                "not_in_terms_sheet"
                if deviation.field == "document_not_in_sheet"
                else "terms_sheet_deviation"
            )
            if flag not in item.flags:
                item.flags.append(flag)
                item.flag_labels.append(copy.LC_SCRUTINY_FLAGS.get(flag, flag))
            item.deviations.append(deviation)
        sheet = check.sheet
        return (
            TermsSheetRef(
                id=sheet.id,
                ref=sheet.ref,
                revision_no=sheet.revision_no,
                status=TermsSheetStatus(sheet.status),
                sales_order_id=sheet.sales_order_id,
                sales_order_ref=None,
            ),
            other,
        )

    @staticmethod
    def _need[T](collaborator: T | None) -> T:
        if collaborator is None:  # pragma: no cover - a wiring mistake, not user input
            raise RuntimeError("LetterOfCreditService is missing an ADR 0099 collaborator")
        return collaborator

    def _need_trade(self) -> LCTradeRepository:
        return self._need(self._trade)

    # --- #349 import lc (ADR 0397): permissions, applicant creation and the approved submission

    def for_member(self, permissions: frozenset[Permission]) -> LetterOfCreditService:
        """Check every read and write against the member's permissions (ADR 0397 §6)."""
        self._permissions = permissions
        return self

    def can_read(self, role: LCRole) -> bool:
        if self._permissions is None:
            return True
        need = _READ_NEEDS[role]
        return need <= self._permissions

    def _ensure_allowed(self, role: LCRole, *, write: bool) -> None:
        if self._permissions is None:
            return
        need = _WRITE_NEEDS[role] if write else _READ_NEEDS[role]
        if not need <= self._permissions:
            raise PermissionDeniedError(
                copy.LC_LIFECYCLE["finance_only"]
                if role is LCRole.APPLICANT
                else "You don't have permission to do that.",
                context={"permissions": sorted(p.value for p in need), "role": role.value},
            )

    def _listed_roles(self, role: LCRole | None) -> list[str] | None:
        if role is not None:
            self._ensure_allowed(role, write=False)
            return [role.value]
        if self._permissions is None:
            return None
        return [r.value for r in LCRole if self.can_read(r)]

    async def _applicant_refs(
        self, rows: list[LetterOfCredit]
    ) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
        """PO refs and supplier names of the applicant LCs on a page: one query each."""
        if self._trade is None:
            return {}, {}
        orders = [r.purchase_order_id for r in rows if r.purchase_order_id is not None]
        parties = [r.beneficiary_party_id for r in rows if r.beneficiary_party_id is not None]
        return (
            await self._trade.purchase_order_refs(orders),
            await self._trade.party_names(parties),
        )

    async def read_of(self, lc: LetterOfCredit) -> LCRead:
        return await self._read(lc, detail=True)

    async def _create_from_body(self, data: LCCreate) -> LCRead:
        """`POST /letters-of-credit` with `role: applicant`: terms by hand or an MT700 copy."""
        self._ensure_allowed(LCRole.APPLICANT, write=True)  # before the body is parsed
        fields, raw, tags, warnings, _ = (
            self._from_mt700(data.mt700) if data.mt700 is not None else self._from_terms(data)
        )
        lc = await self.create_application(
            fields,
            purchase_order_id=data.purchase_order_id,
            beneficiary_party_id=data.beneficiary_party_id,
            raw=raw,
            tags=tags,
            warnings=warnings,
        )
        return await self._read(lc)

    async def check_applicant_links(
        self, purchase_order_id: uuid.UUID | None, beneficiary_party_id: uuid.UUID | None
    ) -> tuple[PurchaseOrder | None, uuid.UUID | None]:
        """The import PO (422 `purchase_order_not_import`, 409 `purchase_order_cancelled`) and the
        supplier (422 `beneficiary_not_supplier`; the PO's supplier when none is given)."""
        trade = self._need_trade()
        po: PurchaseOrder | None = None
        if purchase_order_id is not None:
            po = await trade.purchase_order(purchase_order_id)
            if po is None:
                raise UnprocessableError(
                    copy.LETTERS_OF_CREDIT["purchase_order_not_found"],
                    details={"code": "purchase_order_not_found"},
                )
            if po.trade_direction != TradeDirection.IMPORT.value:
                raise UnprocessableError(
                    copy.LETTERS_OF_CREDIT["purchase_order_not_import"].format(ref=po.ref),
                    details={
                        "code": "purchase_order_not_import",
                        "trade_direction": po.trade_direction,
                    },
                )
            if po.status == PurchaseOrderStatus.CANCELLED.value:
                raise ConflictError(
                    copy.LETTERS_OF_CREDIT["purchase_order_cancelled"].format(ref=po.ref),
                    details={"code": "purchase_order_cancelled"},
                )
            if beneficiary_party_id is None:
                beneficiary_party_id = po.supplier_id
        if beneficiary_party_id is not None:
            party = await trade.party(beneficiary_party_id)
            if party is None or PartyRole.SUPPLIER.value not in party.roles:
                raise UnprocessableError(
                    copy.LETTERS_OF_CREDIT["beneficiary_not_supplier"],
                    details={"code": "beneficiary_not_supplier"},
                )
        return po, beneficiary_party_id

    async def create_application(
        self,
        fields: dict[str, Any],
        *,
        purchase_order_id: uuid.UUID | None,
        beneficiary_party_id: uuid.UUID | None,
        raw: str | None = None,
        tags: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
    ) -> LetterOfCredit:
        """An applicant LC in `application_draft` (ADR 0397 §4), audited."""
        self._ensure_allowed(LCRole.APPLICANT, write=True)
        po, party_id = await self.check_applicant_links(purchase_order_id, beneficiary_party_id)
        number = fields.get("lc_number")
        if number is not None and await self._lcs.get_by_number(number) is not None:
            raise ConflictError(
                copy.LETTERS_OF_CREDIT["number_taken"].format(number=number),
                details={"lc_number": number},
            )
        if raw is None:
            _check_dates(fields)
        lc = await self._lcs.add(
            LetterOfCredit(
                tenant_id=self._ctx.tenant_id,
                role=LCRole.APPLICANT.value,
                status=LCStatus.APPLICATION_DRAFT.value,
                purchase_order_id=po.id if po is not None else None,
                beneficiary_party_id=party_id,
                raw_text=raw,
                tags=tags or {},
                parse_warnings=warnings or [],
                status_changed_at=clock.now(),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                # The LC belongs to the legal entity that placed the order (ADR 0130).
                **({"entity_id": po.entity_id} if po is not None else {}),
                **fields,
            )
        )
        await self._write_clauses(
            lc,
            documents=lc.documents_required_text,
            conditions=lc.additional_conditions_text,
        )
        ref = await self.application_ref(lc)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["application_created"].format(
                ref=ref, currency=lc.currency, amount=f"{lc.amount:f}"
            ),
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.application_created",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_number": lc.lc_number,
                "purchase_order_id": str(lc.purchase_order_id) if lc.purchase_order_id else None,
                "beneficiary_party_id": str(party_id) if party_id else None,
                "source": "mt700" if raw is not None else "manual",
            },
        )
        return lc

    async def application_ref(self, lc: LetterOfCredit) -> str:
        """How an application is named before it has an LC number: its purchase order."""
        if lc.lc_number:
            return lc.lc_number
        if lc.purchase_order_id is not None and self._trade is not None:
            refs = await self._trade.purchase_order_refs([lc.purchase_order_id])
            if lc.purchase_order_id in refs:
                return f"for {refs[lc.purchase_order_id]}"
        return _number(lc)

    async def record_submission(self, lc: LetterOfCredit, approval_id: uuid.UUID) -> None:
        """Audit + event: the application went to Approvals (the LC doesn't move yet)."""
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["application_submitted"].format(
                ref=await self.application_ref(lc)
            ),
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.application_submitted",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={"approval_id": str(approval_id), "version": lc.version},
        )

    async def apply_submission(
        self, lc_id: uuid.UUID, *, version: int, approval_id: uuid.UUID
    ) -> None:
        """The approved `submit_lc_application`: `application_draft → applied`, only at the
        version the approver saw (409 `application_changed` otherwise)."""
        lc = await self.require(lc_id, lock=True)
        if (
            lc.role != LCRole.APPLICANT.value
            or lc.status != LCStatus.APPLICATION_DRAFT.value
            or lc.version != version
        ):
            raise ConflictError(
                copy.LC_LIFECYCLE["application_changed"],
                details={"code": "application_changed", "status": lc.status},
            )
        lc.status = LCStatus.APPLIED.value
        lc.status_reason = None
        lc.status_changed_at = clock.now()
        lc.version += 1
        lc.updated_by = self._ctx.actor_id
        await self._lcs.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=lc.id,
            summary=copy.LC_LIFECYCLE["application_approved"].format(
                ref=await self.application_ref(lc)
            ),
            changes={
                "status": {
                    "from": LCStatus.APPLICATION_DRAFT.value,
                    "to": LCStatus.APPLIED.value,
                }
            },
        )
        await self._events.append(
            self._ctx,
            type="letter_of_credit.status_changed",
            subject_type=SUBJECT,
            subject_id=lc.id,
            payload={
                "lc_number": lc.lc_number,
                "from": LCStatus.APPLICATION_DRAFT.value,
                "to": LCStatus.APPLIED.value,
                "approval_id": str(approval_id),
            },
        )

    # --- end #349


def _ensure_open(lc: LetterOfCredit) -> None:
    if lc.status in {s.value for s in LC_ENDED_STATUSES}:
        raise ConflictError(
            copy.LC_LIFECYCLE["lc_closed"].format(
                number=_number(lc), status=copy.LC_STATUS_LABELS.get(lc.status, lc.status)
            ),
            details={"code": "lc_closed", "status": lc.status},
        )


def _check_dates(fields: dict[str, Any]) -> None:
    expiry = fields.get("expiry_date")
    for field in ("latest_shipment_date", "issue_date"):
        value = fields.get(field)
        if expiry is not None and value is not None and value > expiry:
            raise UnprocessableError(
                copy.LC_LIFECYCLE["dates"], details={"code": "lc_dates", "field": field}
            )


def _utilisation(lc: LetterOfCredit, totals: DrawnTotals) -> Utilisation:
    """Drawings recorded here plus what was drawn before the workspace started (ADR 0114 §4)."""
    return utilisation(
        amount=lc.amount,
        currency=lc.currency,
        tolerance_plus_pct=lc.tolerance_plus_pct,
        tolerance_minus_pct=lc.tolerance_minus_pct,
        partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
        drawn=totals.drawn + lc.opening_drawn_amount,
        settled=totals.settled + lc.opening_settled_amount,
    )


def _link_read(link: LCLink, refs: dict[uuid.UUID, str]) -> LCLinkRead:
    target = link.sales_order_id or link.shipment_id
    assert target is not None
    return LCLinkRead(
        id=link.id,
        subject_type=LCLinkType(link.link_type),
        subject_id=target,
        ref=refs.get(target),
        created_at=link.created_at,
    )


class CoordinatorShipmentLC:
    """`ShipmentLCLink` through the single writer (ADR 0002): a shipment's `lc_id` is a shipment
    detail. A closed or cancelled shipment keeps what it had (the coordinator refuses details)."""

    def __init__(self, coordinator: ShipmentCoordinator) -> None:
        self._coordinator = coordinator

    async def set_lc(self, shipment_id: uuid.UUID, lc_id: uuid.UUID | None) -> None:
        try:
            await self._coordinator.apply(
                shipment_id, DetailsUpdated(changes=ShipmentUpdate(lc_id=lc_id))
            )
        except ConflictError:
            return


# --- #349 import lc (ADR 0397)
_READ_NEEDS: dict[LCRole, frozenset[Permission]] = {
    LCRole.BENEFICIARY: frozenset({Permission.TRADE_READ}),
    LCRole.APPLICANT: frozenset({Permission.TRADE_READ, Permission.FINANCE_READ}),
}
_WRITE_NEEDS: dict[LCRole, frozenset[Permission]] = {
    LCRole.BENEFICIARY: frozenset({Permission.TRADE_WRITE}),
    LCRole.APPLICANT: frozenset({Permission.FINANCE_WRITE}),
}


def _number(lc: LetterOfCredit) -> str:
    """The LC number, or how an application without one reads in summaries."""
    return lc.lc_number or copy.LC_LIFECYCLE["no_number"]


def transition_conflict(code: str, current: LCStatus, to: LCStatus) -> ConflictError:
    """The 409 a refused move answers (`details.code` = the lifecycle's code)."""
    return ConflictError(
        copy.LC_LIFECYCLE[code].format(
            status=copy.LC_STATUS_LABELS.get(current.value, current.value),
            to=copy.LC_STATUS_LABELS.get(to.value, to.value),
        ),
        details={"code": code, "from": current.value, "to": to.value},
    )


# --- end #349
