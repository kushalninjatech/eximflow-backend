"""Party business logic: master data for customers, suppliers, forwarders, brokers, banks...

Every write records an audit entry and a domain event in the same transaction.
"""

from __future__ import annotations

import builtins
import uuid

from app.core import clock
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import NotFoundError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.party import Contact, Party, PartyAddress
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.schemas.pagination import Page
from app.schemas.party import (
    AddressCreate,
    AddressRead,
    AddressUpdate,
    ContactCreate,
    ContactRead,
    ContactUpdate,
    PartyCreate,
    PartyDetail,
    PartyRead,
    PartyUpdate,
)

SUBJECT = "party"


class PartyService:
    def __init__(
        self,
        ctx: TenantContext,
        parties: PartyRepository,
        addresses: PartyAddressRepository,
        contacts: ContactRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._parties = parties
        self._addresses = addresses
        self._contacts = contacts
        self._audit = audit
        self._events = events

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
        party.archived_at = clock.now()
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
        contact.archived_at = clock.now()
        await self._contacts.flush()
        await self._record_child(party_id, f"contact {contact.name} removed")

    # ---------------------------------------------------------------- helpers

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
