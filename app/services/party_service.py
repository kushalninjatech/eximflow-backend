"""Party business logic: master data for customers, suppliers, forwarders, brokers, banks...

Every write records an audit entry and a domain event in the same transaction. Tax ids are
validated by the country pack of the party's country (ADR 0078); `TAX`/`OTHER` are untyped ids
(imports use `TAX` when no pack type matches) and are kept as written.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.access_constants import PartyGroupBy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.party import Contact, Party, PartyAddress
from app.packs.base import normalize_tax_id
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import PaymentTermRepository
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.schemas.pagination import Page
from app.schemas.party import (
    AddressCreate,
    AddressRead,
    AddressUpdate,
    ContactCreate,
    ContactRead,
    ContactUpdate,
    PartyBoard,
    PartyCreate,
    PartyDetail,
    PartyGroup,
    PartyRead,
    PartyUpdate,
)

SUBJECT = "party"
# Untyped tax ids: kept as written (imports type what the pack recognises, ADR 0037).
UNTYPED_TAX_IDS = frozenset({"TAX", "OTHER"})
BOARD_PER_GROUP = 20


def validate_tax_ids(
    country: str, tax_ids: builtins.list[dict[str, Any]]
) -> builtins.list[dict[str, Any]]:
    """Each id checked by the country pack; returns the normalised list (ADR 0078)."""
    pack = get_pack(country)
    out: builtins.list[dict[str, Any]] = []
    for entry in tax_ids:
        kind = str(entry.get("type", "")).strip().upper()
        raw = str(entry.get("value", ""))
        if kind in UNTYPED_TAX_IDS or (not pack.tax_ids and pack.tax_id_type(kind) is None):
            out.append({"type": kind, "value": normalize_tax_id(raw) or raw.strip()})
            continue
        t = pack.tax_id_type(kind)
        if t is None:
            allowed = ", ".join([x.code for x in pack.tax_ids] + sorted(UNTYPED_TAX_IDS))
            raise UnprocessableError(
                copy.COMPANY["tax_id_type_unknown"].format(
                    type=kind, country=pack.name, allowed=allowed
                ),
                details={"code": "tax_id_type_unknown", "type": kind, "country": country},
            )
        result = t.validate(raw)
        if not result.ok or result.value is None:
            raise UnprocessableError(
                copy.COMPANY["tax_id_invalid"].format(type=kind, message=result.message),
                details={
                    "code": "tax_id_invalid",
                    "type": kind,
                    "validation": result.code.value if result.code else None,
                },
            )
        out.append({"type": t.code, "value": result.value})
    return out


class PartyService:
    def __init__(
        self,
        ctx: TenantContext,
        parties: PartyRepository,
        addresses: PartyAddressRepository,
        contacts: ContactRepository,
        audit: AuditRepository,
        events: EventRepository,
        payment_terms: PaymentTermRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._parties = parties
        self._addresses = addresses
        self._contacts = contacts
        self._audit = audit
        self._events = events
        self._payment_terms = payment_terms

    # ---------------------------------------------------------------- parties

    async def list(
        self,
        *,
        role: str | None = None,
        country: str | None = None,
        q: str | None = None,
        include_inactive: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PartyRead]:
        rows, next_cursor = await self._parties.search(
            role=role,
            country=country,
            q=q,
            include_inactive=include_inactive,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[PartyRead.model_validate(p) for p in rows], next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: PartyGroupBy,
        role: str | None = None,
        country: str | None = None,
        q: str | None = None,
        include_inactive: bool = False,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> PartyBoard:
        filters: dict[str, Any] = {
            "role": role,
            "country": country,
            "q": q,
            "include_inactive": include_inactive or group_by is PartyGroupBy.STATUS,
        }
        counts = dict(await self._parties.group_counts(group_by.value, **filters))
        heads = await self._parties.group_heads(group_by.value, per_group, **filters)
        items: dict[str, builtins.list[PartyRead]] = {}
        for key, party in heads:
            items.setdefault(key, []).append(PartyRead.model_validate(party))
        keys = list(counts)
        if show_empty:
            every = {
                PartyGroupBy.ROLE: [r.value for r in PartyRole],
                PartyGroupBy.STATUS: ["active", "inactive"],
                PartyGroupBy.COUNTRY: [],
            }[group_by]
            keys += [k for k in every if k not in counts]
        groups = []
        for key in keys:
            rows = items.get(key, [])
            more = len(rows) > per_group
            groups.append(
                PartyGroup(
                    key=key,
                    label=_group_label(group_by, key),
                    count=counts.get(key, 0),
                    items=rows[:per_group],
                    next_cursor=None if not more else _cursor_after(rows[per_group - 1]),
                )
            )
        return PartyBoard(group_by=group_by, groups=groups)

    async def get(self, party_id: uuid.UUID) -> PartyDetail:
        party = await self._require(party_id)
        addresses = await self._addresses.for_party(party_id)
        contacts = await self._contacts.for_party(party_id)
        return PartyDetail.model_validate(
            {
                **PartyRead.model_validate(party).model_dump(),
                "addresses": [AddressRead.model_validate(a) for a in addresses],
                "contacts": [ContactRead.model_validate(c) for c in contacts],
            }
        )

    async def create(self, data: PartyCreate) -> PartyRead:
        values = data.model_dump(mode="json")
        values["tax_ids"] = validate_tax_ids(data.country, values["tax_ids"])
        values["payment_term_id"] = data.payment_term_id
        await self._check_payment_term(data.payment_term_id)
        party = await self._parties.add(
            Party(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{**values, "credit_limit_amount": data.credit_limit_amount},
            )
        )
        read = PartyRead.model_validate(party)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=party.id,
            summary=f"Added {party.legal_name}",
        )
        await self._events.append(
            self._ctx,
            type="party.created",
            subject_type=SUBJECT,
            subject_id=party.id,
            payload={"legal_name": party.legal_name, "roles": party.roles},
        )
        return read

    async def update(
        self, party_id: uuid.UUID, data: PartyUpdate, *, expected_version: int
    ) -> PartyRead:
        party = await self._require(party_id, lock=True)
        ensure_version(expected_version, party.version)
        before = PartyRead.model_validate(party).model_dump(mode="json")
        changes = data.model_dump(mode="json", exclude_unset=True)
        if "credit_limit_amount" in changes:
            changes["credit_limit_amount"] = data.credit_limit_amount
        if "tax_ids" in changes or "country" in changes:
            changes["tax_ids"] = validate_tax_ids(
                changes.get("country") or party.country,
                changes.get("tax_ids", party.tax_ids),
            )
        if "payment_term_id" in changes:
            changes["payment_term_id"] = data.payment_term_id
            await self._check_payment_term(data.payment_term_id)
        for field, value in changes.items():
            setattr(party, field, value)
        party.version += 1
        party.updated_by = self._ctx.actor_id
        await self._parties.flush()
        await self._parties.refresh(party)
        read = PartyRead.model_validate(party)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=party.id,
                summary=f"Updated {party.legal_name}",
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="party.updated",
                subject_type=SUBJECT,
                subject_id=party.id,
                payload={"fields": sorted(diff)},
            )
        return read

    async def delete(self, party_id: uuid.UUID, *, expected_version: int) -> None:
        party = await self._require(party_id, lock=True)
        ensure_version(expected_version, party.version)
        party.deleted_at = clock.now()
        party.version += 1
        party.updated_by = self._ctx.actor_id
        await self._parties.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.DELETE,
            subject_type=SUBJECT,
            subject_id=party.id,
            summary=f"Deleted {party.legal_name}",
        )
        await self._events.append(
            self._ctx, type="party.deleted", subject_type=SUBJECT, subject_id=party.id
        )

    # ---------------------------------------------------------------- addresses

    async def list_addresses(self, party_id: uuid.UUID) -> builtins.list[AddressRead]:
        await self._require(party_id)
        return [AddressRead.model_validate(a) for a in await self._addresses.for_party(party_id)]

    async def add_address(self, party_id: uuid.UUID, data: AddressCreate) -> AddressRead:
        await self._require(party_id)
        if data.is_default:
            await self._addresses.clear_default(party_id, data.kind)
        address = await self._addresses.add(
            PartyAddress(
                tenant_id=self._ctx.tenant_id, party_id=party_id, **data.model_dump(mode="json")
            )
        )
        await self._record_child(party_id, "address added")
        return AddressRead.model_validate(address)

    async def update_address(
        self, party_id: uuid.UUID, address_id: uuid.UUID, data: AddressUpdate
    ) -> AddressRead:
        address = await self._addresses.get_for_party(party_id, address_id)
        if address is None:
            raise NotFoundError("Address not found.", context={"address_id": str(address_id)})
        changes = data.model_dump(mode="json", exclude_unset=True)
        if changes.get("is_default"):
            await self._addresses.clear_default(party_id, changes.get("kind", address.kind))
        for field, value in changes.items():
            setattr(address, field, value)
        await self._addresses.flush()
        await self._record_child(party_id, "address updated")
        return AddressRead.model_validate(address)

    async def delete_address(self, party_id: uuid.UUID, address_id: uuid.UUID) -> None:
        address = await self._addresses.get_for_party(party_id, address_id)
        if address is None:
            raise NotFoundError("Address not found.", context={"address_id": str(address_id)})
        await self._addresses.delete(address)
        await self._record_child(party_id, "address removed")

    # ---------------------------------------------------------------- contacts

    async def list_contacts(self, party_id: uuid.UUID) -> builtins.list[ContactRead]:
        await self._require(party_id)
        return [ContactRead.model_validate(c) for c in await self._contacts.for_party(party_id)]

    async def add_contact(self, party_id: uuid.UUID, data: ContactCreate) -> ContactRead:
        await self._require(party_id)
        if data.is_primary:
            await self._contacts.clear_primary(party_id)
        contact = await self._contacts.add(
            Contact(
                tenant_id=self._ctx.tenant_id, party_id=party_id, **data.model_dump(mode="json")
            )
        )
        await self._record_child(party_id, f"contact {contact.name} added")
        return ContactRead.model_validate(contact)

    async def update_contact(
        self, party_id: uuid.UUID, contact_id: uuid.UUID, data: ContactUpdate
    ) -> ContactRead:
        contact = await self._contacts.get_for_party(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        changes = data.model_dump(mode="json", exclude_unset=True)
        if changes.get("is_primary"):
            await self._contacts.clear_primary(party_id)
        for field, value in changes.items():
            setattr(contact, field, value)
        await self._contacts.flush()
        await self._record_child(party_id, f"contact {contact.name} updated")
        return ContactRead.model_validate(contact)

    async def delete_contact(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> None:
        contact = await self._contacts.get_for_party(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        contact.deleted_at = clock.now()
        await self._contacts.flush()
        await self._record_child(party_id, f"contact {contact.name} removed")

    # ---------------------------------------------------------------- helpers

    async def _check_payment_term(self, term_id: uuid.UUID | None) -> None:
        if term_id is None or self._payment_terms is None:
            return
        if await self._payment_terms.get_live(term_id) is None:
            raise UnprocessableError(
                copy.PAYMENT_TERMS["not_found"], details={"code": "payment_term_not_found"}
            )

    async def _require(self, party_id: uuid.UUID, *, lock: bool = False) -> Party:
        party = await self._parties.get_live(party_id, lock=lock)
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        return party

    async def _record_child(self, party_id: uuid.UUID, summary: str) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=party_id,
            summary=summary[:1].upper() + summary[1:],
        )


def _group_label(group: PartyGroupBy, key: str) -> str:
    if group is PartyGroupBy.COUNTRY:
        from app.services.compose.formatting import country_name

        return country_name(key)
    return key.replace("_", " ").capitalize()


def _cursor_after(party: PartyRead) -> str:
    """The list endpoint's cursor after this party (sort: legal name, id)."""
    from app.core.pagination import encode_cursor

    return encode_cursor((party.legal_name, party.id))
