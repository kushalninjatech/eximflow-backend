"""The hook the duty-relief ledgers plug into (ADR 0126; built in P1, "incentives-ext").

A relief (EU inward processing, Mexico IMMEX, India Advance Authorisation...) is tracked as claims,
one per shipment: the import placed under the relief (or the export that discharges it), with the
pack's discharge deadline and the authorisation number as a claim fact. The P1 ledger groups those
entries per authorisation (quantities in, discharged, still open; the closing return). Until it
exists, `NoReliefLedger` takes the calls; the incentive service calls the hook in the same
transaction whenever a relief claim is recorded or changes, so a ledger never misses an entry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from app.core import copy
from app.core.constants import AuditAction, TradeDirection
from app.core.payment_constants import ISSUED_INVOICE_STATUSES, IncentiveStatus
from app.core.tenancy import TenantContext
from app.models.payments import IncentiveClaim
from app.models.relief import (
    ReliefAuthorisation,
    ReliefAuthorisationLink,
    ReliefLinkKind,
    ReliefLinkSource,
)
from app.packs.base import IncentiveProgram, ProgrammeKind
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.relief import ReliefRepository


@dataclass(frozen=True)
class ReliefEntry:
    """A relief claim as the ledger sees it."""

    claim_id: uuid.UUID
    pack_code: str
    programme_code: str
    claim_type: str | None
    shipment_id: uuid.UUID
    # The authorisation it belongs to (the pack's `ReliefTerms.authorisation_fact`), if recorded.
    authorisation_ref: str | None
    declaration_ref: str | None
    declaration_date: date | None
    status: str
    deadline: date | None


class ReliefLedger(Protocol):
    async def entry_changed(self, entry: ReliefEntry) -> None:
        """A relief claim was recorded or changed (status, declaration, deadline, facts)."""
        ...


class NoReliefLedger:
    """No ledger yet (P1): entries stay on the claims."""

    async def entry_changed(self, entry: ReliefEntry) -> None:
        del entry


# ================================================================ the ledger (ADR 0376)

LICENCE_SUBJECT = "licence"
# The claim fact that holds the authorisation number when a pack doesn't say (ADR 0126).
DEFAULT_AUTHORISATION_FACT = "authorisation_ref"
# A claim link covers the whole declaration, not one of its lines.
CLAIM_LINE_NO = 0


def authorisation_fact(program: IncentiveProgram) -> str:
    return program.relief.authorisation_fact if program.relief else DEFAULT_AUTHORISATION_FACT


def link_kind(program: IncentiveProgram) -> ReliefLinkKind:
    """An import-side relief's claims debit the entitlement; an export-side one's discharge the
    obligation."""
    if program.direction is TradeDirection.IMPORT:
        return ReliefLinkKind.IMPORT
    return ReliefLinkKind.EXPORT


async def licence_event(
    ctx: TenantContext,
    events: EventRepository,
    authorisation: ReliefAuthorisation,
    type_: str,
    **extra: Any,
) -> None:
    # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
    await events.append(
        ctx,
        type=type_,
        subject_type=LICENCE_SUBJECT,
        subject_id=authorisation.id,
        payload={
            "label": copy.LICENCE_EVENTS[type_],
            "number": authorisation.number,
            "programme": authorisation.programme_code,
            "status": authorisation.status,
            **extra,
        },
    )


class AuthorisationLedger:
    """The duty-relief ledger: each relief claim naming a live authorisation's number has one
    `source=claim` link on it, kept in step with the claim in the caller's transaction.

    A claim is linked once it has its declaration (number and date) and isn't rejected; the
    link's kind follows the programme's direction, its value the linked customs declaration's
    value, else the claim's issued invoice, when either is in the authorisation's currency (zero
    otherwise, flagged `claim_value_missing` on the licence). A claim naming no live authorisation
    is ignored; the authorisation's create path picks it up later (`rescan`).
    """

    def __init__(
        self,
        ctx: TenantContext,
        repo: ReliefRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._audit = audit
        self._events = events

    async def entry_changed(self, entry: ReliefEntry) -> None:
        program = get_pack(entry.pack_code).incentive_program(entry.programme_code)
        if program is None or program.kind is not ProgrammeKind.RELIEF:
            return
        claim = await self._repo.claim(entry.claim_id)
        if claim is None:
            return
        number = (entry.authorisation_ref or "").strip()
        target: ReliefAuthorisation | None = None
        if number and _linkable(claim):
            target = await self._repo.find_live(
                claim.pack_code, claim.programme_code, number, lock=True
            )
        await self._sync(claim, program, target)

    async def rescan(self, authorisation: ReliefAuthorisation, program: IncentiveProgram) -> int:
        """Link the claims recorded before the authorisation existed. Returns how many."""
        claims = await self._repo.claims_naming(
            authorisation.pack_code,
            authorisation.programme_code,
            authorisation_fact(program),
            authorisation.number,
        )
        linked = 0
        for claim in claims:
            if _linkable(claim):
                await self._sync(claim, program, authorisation)
                linked += 1
        return linked

    async def _sync(
        self,
        claim: IncentiveClaim,
        program: IncentiveProgram,
        target: ReliefAuthorisation | None,
    ) -> None:
        existing = await self._repo.claim_link(claim.id)
        if existing is not None and (target is None or existing.authorisation_id != target.id):
            # The claim no longer names that authorisation (or was rejected): the link goes.
            held_id, document_ref = existing.authorisation_id, existing.document_ref
            await self._repo.remove_link(existing)
            held = await self._repo.get_one(held_id, lock=True)
            if held is not None:
                await self._touched(held, "licence.link_removed", claim, document_ref)
            existing = None
        if target is None or claim.declaration_ref is None or claim.declaration_date is None:
            return
        fields: dict[str, Any] = {
            "kind": link_kind(program).value,
            "customs_declaration_id": claim.customs_declaration_id,
            "document_ref": claim.declaration_ref[:64],
            "document_date": claim.declaration_date,
            "value": await self._claim_value(claim, target.currency),
        }
        if existing is None:
            await self._repo.add_link(
                ReliefAuthorisationLink(
                    tenant_id=self._ctx.tenant_id,
                    authorisation_id=target.id,
                    source=ReliefLinkSource.CLAIM.value,
                    claim_id=claim.id,
                    line_no=CLAIM_LINE_NO,
                    created_by=self._ctx.actor_id,
                    **fields,
                )
            )
            await self._touched(target, "licence.link_added", claim, fields["document_ref"])
            return
        changes = {
            name: {"from": _plain(getattr(existing, name)), "to": _plain(value)}
            for name, value in fields.items()
            if getattr(existing, name) != value
        }
        if not changes:
            return
        for name, value in fields.items():
            setattr(existing, name, value)
        await self._repo.flush()
        await self._touched(
            target, "licence.link_changed", claim, fields["document_ref"], changes=changes
        )

    async def _claim_value(self, claim: IncentiveClaim, currency: str) -> Decimal:
        if claim.customs_declaration_id is not None:
            declared = await self._repo.declaration_value(claim.customs_declaration_id)
            if (
                declared is not None
                and declared.value is not None
                and declared.currency == currency
            ):
                return declared.value
        if claim.invoice_id is not None:
            invoice = await self._repo.invoice(claim.invoice_id)
            if (
                invoice is not None
                and invoice.currency == currency
                and invoice.status in ISSUED_INVOICE_STATUSES
            ):
                return invoice.total_amount
        return Decimal(0)

    async def _touched(
        self,
        authorisation: ReliefAuthorisation,
        type_: str,
        claim: IncentiveClaim,
        document_ref: str,
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        """A claim moved the ledger: the licence's version moves too (its read changed)."""
        authorisation.version += 1
        authorisation.updated_by = self._ctx.actor_id
        await self._repo.flush()
        summary_key = type_.removeprefix("licence.")
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=LICENCE_SUBJECT,
            subject_id=authorisation.id,
            summary=copy.LICENCES[summary_key].format(
                number=authorisation.number, document=document_ref
            )[:500],
            changes={"claim_id": {"from": None, "to": str(claim.id)}, **(changes or {})},
        )
        await licence_event(
            self._ctx,
            self._events,
            authorisation,
            type_,
            source=ReliefLinkSource.CLAIM.value,
            claim_id=str(claim.id),
        )


def _linkable(claim: IncentiveClaim) -> bool:
    """A claim debits or discharges once its declaration is recorded, unless it was rejected."""
    return (
        claim.status != IncentiveStatus.REJECTED.value
        and bool(claim.declaration_ref)
        and claim.declaration_date is not None
    )


def _plain(value: object) -> object:
    if value is None or isinstance(value, str | int):
        return value
    if isinstance(value, Decimal):
        return f"{value.normalize():f}"
    return str(value)
