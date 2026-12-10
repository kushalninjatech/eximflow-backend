"""Outbox action `approval.change_buyer_commitment` for Purser's drafted quotation (#632, ADR 0063).

Runs in the dispatcher's claim transaction once a person approved the draft (a buyer commitment is
never automatic). It creates a **draft** quotation through `QuotationService.create`, in the
approval's legal entity (#631) or the workspace default, with the customer, currency, incoterm and
lines as approved, and links it back with `quotations.source_approval_id`. Nothing goes to the
buyer: a person reviews and sends it from Quotations.

Idempotent: a quotation already linked to the approval is left alone (a unique index makes a
concurrent second insert fail, and its retry finds the row). Refusals fail the item visibly with a
specific code (`ConflictError` with `details.code`, mapped by the dispatcher):

- `no_handler`: another kind of buyer commitment (no handler for it yet, as before);
- `quotation_entity_out_of_scope`: the approver is no longer an active member, or no longer works
  in the quotation's entity;
- `quotation_draft_invalid`: the draft can't become a valid quotation (no incoterm in the draft or
  on the party, the customer or a product archived, the entity archived...).

An incoterm is never guessed: the draft's, else the party's default, else the item is refused.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError

from app.core import copy
from app.core.constants import ActorType, MembershipStatus
from app.core.exceptions import AppError, ConflictError
from app.core.tenancy import TenantContext
from app.models.approval import Approval
from app.models.outbox import OutboxItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.company import PaymentTermRepository
from app.repositories.entity import LegalEntityRepository, MembershipEntityRepository
from app.repositories.identity import TenantRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.orders import (
    OrderLookupRepository,
    PurchaseOrderLineRepository,
    PurchaseOrderRepository,
    QuotationLineRepository,
    QuotationRepository,
    RequirementLineRepository,
    RequirementRepository,
    SalesOrderLineRepository,
    SalesOrderRepository,
)
from app.repositories.records import MemberDirectory
from app.repositories.reliability import TimerRepository
from app.schemas.orders import QuotationCreate
from app.services.numbering_service import NumberingService
from app.services.order_support import OrderRepositories
from app.services.quotation_service import QuotationService

OUT_OF_SCOPE = "quotation_entity_out_of_scope"
DRAFT_INVALID = "quotation_draft_invalid"
REFUSALS = frozenset({OUT_OF_SCOPE, DRAFT_INVALID})


def _refuse(code: str) -> ConflictError:
    return ConflictError(copy.OUTBOX_ERRORS.get(code, code), details={"code": code})


def _uuid(raw: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


def _order_repositories(repos: ApprovalRepositories) -> OrderRepositories:
    db = repos.session
    return OrderRepositories(
        requirements=RequirementRepository(db),
        requirement_lines=RequirementLineRepository(db),
        quotations=QuotationRepository(db),
        quotation_lines=QuotationLineRepository(db),
        sales_orders=SalesOrderRepository(db),
        sales_order_lines=SalesOrderLineRepository(db),
        purchase_orders=PurchaseOrderRepository(db),
        purchase_order_lines=PurchaseOrderLineRepository(db),
        lookups=OrderLookupRepository(db),
        tenants=TenantRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        timers=TimerRepository(db),
        payment_terms=PaymentTermRepository(db),
        # The entity is validated (live) like a person's create.
        entities=LegalEntityRepository(db),
    )


async def _approver_name(repos: ApprovalRepositories, approval: Approval) -> str:
    """The approver's name, when they may still work in the quotation's entity."""
    decider = approval.decided_by
    if decider is None:
        raise _refuse(OUT_OF_SCOPE)
    membership = await repos.memberships.get_by_user(decider)
    if membership is None or membership.status != MembershipStatus.ACTIVE.value:
        raise _refuse(OUT_OF_SCOPE)
    member = (await MemberDirectory(repos.session).by_ids([decider])).get(decider)
    if member is None:  # the user account itself is deactivated
        raise _refuse(OUT_OF_SCOPE)
    return member.full_name


async def _check_scope(
    repos: ApprovalRepositories, approval: Approval, entity_id: uuid.UUID
) -> None:
    assert approval.decided_by is not None
    membership = await repos.memberships.get_by_user(approval.decided_by)
    assert membership is not None
    limited, _ = await MembershipEntityRepository(repos.session).scope_of(membership.id)
    if limited and entity_id not in limited:
        raise _refuse(OUT_OF_SCOPE)


def _notes(name: str, lines: list[dict[str, Any]]) -> str:
    refs = list(dict.fromkeys(str(ln["price_source"]) for ln in lines if ln.get("price_source")))
    return copy.PURSER["quotation_from_approval"].format(
        name=name, refs=", ".join(refs) if refs else "none"
    )


async def handle_purser_quotation(
    ctx: TenantContext, repos: ApprovalRepositories, item: OutboxItem
) -> None:
    outer: dict[str, Any] = item.payload if isinstance(item.payload, dict) else {}
    inner = outer.get("payload")
    draft: dict[str, Any] = inner if isinstance(inner, dict) else {}
    if draft.get("document_kind") != "quotation":
        # Other buyer commitments have no handler yet: they fail exactly as before.
        raise ConflictError(copy.OUTBOX_ERRORS["no_handler"], details={"code": "no_handler"})
    approval_id = _uuid(outer.get("approval_id")) or item.approval_id
    approval = await repos.approvals.get(approval_id) if approval_id else None
    if approval is None:
        raise _refuse(DRAFT_INVALID)
    quotations = QuotationRepository(repos.session)
    if await quotations.by_source_approval(approval.id) is not None:
        return  # already created for this approval (a re-run)

    name = await _approver_name(repos, approval)
    # Everything from here refuses the item instead of retrying it forever: the default entity,
    # the scope check, the party, the incoterm and the quotation itself.
    try:
        entities = LegalEntityRepository(repos.session)
        entity_id = approval.entity_id or (await entities.default()).id
        await _check_scope(repos, approval, entity_id)

        customer_id = (
            _uuid(outer.get("subject_id")) if outer.get("subject_type") == "party" else None
        )
        party = await repos.parties.get_live(customer_id) if customer_id else None
        if party is None:
            raise _refuse(DRAFT_INVALID)
        incoterm, place = draft.get("incoterm"), None
        if not incoterm:
            incoterm, place = party.default_incoterm, party.default_incoterm_place
        if not incoterm:
            raise _refuse(DRAFT_INVALID)  # never guessed
        raw_lines = draft.get("lines")
        lines: list[dict[str, Any]] = (
            [ln for ln in raw_lines if isinstance(ln, dict)] if isinstance(raw_lines, list) else []
        )

        actor = TenantContext(
            tenant_id=ctx.tenant_id,
            actor_type=ActorType.HUMAN,
            actor_id=approval.decided_by,
            request_id=ctx.request_id,
            entity_id=entity_id,
        )
        tenant = await repos.tenants.get(ctx.tenant_id)
        numbering = NumberingService(
            actor,
            NumberingRepository(repos.session),
            AuditRepository(repos.session),
            fiscal_year_start_month=tenant.fiscal_year_start_month if tenant else 1,
        )
        service = QuotationService(
            actor, _order_repositories(repos), numbering, costs_visible=False
        )
        data = QuotationCreate.model_validate(
            {
                "customer_id": party.id,
                "entity_id": entity_id,
                "currency": draft.get("currency"),
                "incoterm": incoterm,
                "incoterm_place": place,
                "notes": _notes(name, lines),
                # In the draft's order; a null price stays null (the quotation isn't fully priced).
                "lines": [
                    {
                        "product_id": ln.get("product_id"),
                        "description": ln.get("name"),
                        "quantity": ln.get("quantity"),
                        "unit": ln.get("unit"),
                        "unit_price": ln.get("unit_price"),
                    }
                    for ln in lines
                ],
            }
        )
        created = await service.create(data)
    except (ValidationError, AppError, AssertionError) as exc:
        if isinstance(exc, ConflictError) and (exc.details or {}).get("code") in REFUSALS:
            raise
        raise _refuse(DRAFT_INVALID) from exc
    quotation = await quotations.get(created.id)
    assert quotation is not None
    quotation.source_approval_id = approval.id
    await quotations.flush()
