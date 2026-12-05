"""Party business logic: master data for customers, suppliers, forwarders, brokers, banks...

Every write records an audit entry (field-level changes) and a domain event in the same
transaction. Parties, contacts and addresses are archived, never deleted (ADR 0074): archiving a
party is refused while open work (orders, shipments, invoices) still uses it. Tax ids are
validated by the country pack of the party's country (ADR 0078, 0119): a refused id is a 422 naming
the field; accepted ids are stored with their status (`verified`, `format_checked`, or
`unverified` for untyped `TAX`/`OTHER` ids and countries without a pack that knows tax ids).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime
from typing import Any

from app.core import clock, copy
from app.core.access_constants import PartyGroupBy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    FieldError,
    NotFoundError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.setup_constants import UNTYPED_TAX_IDS, TaxIdStatus
from app.core.tenancy import TenantContext
from app.models.party import Contact, Party, PartyAddress
from app.packs.registry import get_pack
from app.packs.tax_id_check import TaxIdAssessment, allowed_types, assess_tax_ids
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import DependentsRepository
from app.repositories.company import PaymentTermRepository
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.repositories.records import MemberDirectory  # --- #299 salesperson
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
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "party"
BOARD_PER_GROUP = 20
__all__ = ["UNTYPED_TAX_IDS", "PartyService", "validate_tax_ids"]


def validate_tax_ids(
    country: str, tax_ids: builtins.list[dict[str, Any]]
) -> builtins.list[dict[str, Any]]:
    """Each id checked by the country pack (ADR 0078, 0119): returns the normalised list with each
    id's status, or raises 422 naming every id the pack refuses (`errors[].loc` points at it)."""
    assessed = assess_tax_ids(country, tax_ids)
    errors: builtins.list[FieldError] = []
    for n, a in enumerate(assessed):
        if a.ok:
            continue
        field = "type" if a.unknown_type else "value"
        msg = _tax_id_message(country, a)
        code = a.issue.code.value if a.issue is not None else "tax_id.invalid"
        errors.append({"loc": ["body", "tax_ids", n, field], "msg": msg, "type": code})
    if errors:
        first = next(a for a in assessed if not a.ok)
        details: dict[str, Any] = {
            "code": "tax_id_type_unknown" if first.unknown_type else "tax_id_invalid",
            "type": first.type,
            "country": country,
            "validation": first.issue.code.value if first.issue is not None else None,
        }
        message = (
            errors[0]["msg"]
            if len(errors) == 1
            else copy.COMPANY["tax_ids_invalid"].format(count=len(errors))
        )
        raise UnprocessableError(message, details=details, errors=errors)
    return [a.stored() for a in assessed]


def _tax_id_message(country: str, a: TaxIdAssessment) -> str:
    if a.unknown_type:
        pack = get_pack(country)
        return copy.COMPANY["tax_id_type_unknown"].format(
            type=a.type, country=pack.name, allowed=", ".join(allowed_types(pack))
        )
    detail = a.issue.message if a.issue is not None else ""
    return copy.COMPANY["tax_id_invalid"].format(type=a.type, message=detail)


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
        dependents: DependentsRepository | None = None,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._parties = parties
        self._addresses = addresses
        self._contacts = contacts
        self._audit = audit
        self._events = events
        self._payment_terms = payment_terms
        self._dependents = dependents
        self._permissions = permissions

    # ---------------------------------------------------------------- parties

    async def list(
        self,
        *,
        role: str | None = None,
        country: str | None = None,
        q: str | None = None,
        include_inactive: bool = False,
        include_archived: bool = False,
        tax_id_status: TaxIdStatus | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PartyRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._parties.search(
            role=role,
            country=country,
            q=q,
            include_inactive=include_inactive,
            include_archived=include_archived,
            tax_id_status=tax_id_status.value if tax_id_status is not None else None,
            cursor=cursor,
            limit=limit,
        )
        reads = [PartyRead.model_validate(p) for p in rows]
        return Page(items=await self._named(reads), next_cursor=next_cursor)  # --- #299

    async def board(
        self,
        *,
        group_by: PartyGroupBy,
        role: str | None = None,
        country: str | None = None,
        q: str | None = None,
        include_inactive: bool = False,
        include_archived: bool = False,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> PartyBoard:
        ensure_can_see_archived(self._permissions, include_archived)
        filters: dict[str, Any] = {
            "role": role,
            "country": country,
            "q": q,
            "include_inactive": include_inactive or group_by is PartyGroupBy.STATUS,
            "include_archived": include_archived,
        }
        counts = dict(await self._parties.group_counts(group_by.value, **filters))
        heads = await self._parties.group_heads(group_by.value, per_group, **filters)
        items: dict[str, builtins.list[PartyRead]] = {}
        named = await self._named([PartyRead.model_validate(p) for _, p in heads])  # --- #299
        for (key, _), read in zip(heads, named, strict=True):
            items.setdefault(key, []).append(read)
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
        """Archived parties stay readable (records that used them link here)."""
        party = await self._parties.get(party_id)
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        addresses = await self._addresses.for_party(party_id)
        contacts = await self._contacts.for_party(party_id)
        return PartyDetail.model_validate(
            {
                **(await self._named([PartyRead.model_validate(party)]))[0].model_dump(),
                "addresses": [AddressRead.model_validate(a) for a in addresses],
                "contacts": [ContactRead.model_validate(c) for c in contacts],
            }
        )

    async def create(self, data: PartyCreate) -> PartyRead:
        values = data.model_dump(mode="json")
        values["tax_ids"] = validate_tax_ids(data.country, values["tax_ids"])
        values["payment_term_id"] = data.payment_term_id
        await self._check_payment_term(data.payment_term_id)
        # --- #299 salesperson
        values["salesperson_user_id"] = data.salesperson_user_id
        await self._check_salesperson(data.salesperson_user_id)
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
            changes=changes_between({}, read.model_dump(mode="json"), fields=values),
        )
        await self._events.append(
            self._ctx,
            type="party.created",
            subject_type=SUBJECT,
            subject_id=party.id,
            payload={"legal_name": party.legal_name, "roles": party.roles},
        )
        return (await self._named([read]))[0]  # --- #299

    async def update(
        self, party_id: uuid.UUID, data: PartyUpdate, *, expected_version: int
    ) -> PartyRead:
        party = await self._require(party_id, lock=True, write=True)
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
        # --- #299 salesperson
        if "salesperson_user_id" in changes:
            changes["salesperson_user_id"] = data.salesperson_user_id
            await self._check_salesperson(data.salesperson_user_id)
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
        return (await self._named([read]))[0]  # --- #299

    async def delete(self, party_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074): 409 with the open work that still uses the party."""
        party = await self._require(party_id, lock=True, write=True)
        ensure_version(expected_version, party.version)
        if self._dependents is not None:
            ensure_no_dependents(await self._dependents.of_party(party.id))
        await self._set_archived(party, clock.now())

    async def restore(self, party_id: uuid.UUID) -> PartyRead:
        ensure_can_see_archived(self._permissions, True)
        party = await self._parties.get_for_update(party_id)
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        if party.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        ensure_not_merged(party)
        await self._set_archived(party, None)
        return (await self._named([PartyRead.model_validate(party)]))[0]  # --- #299

    async def _set_archived(self, party: Party, at: datetime | None) -> None:
        before = jsonable(party.archived_at)
        party.archived_at = at
        party.version += 1
        party.updated_by = self._ctx.actor_id
        await self._parties.flush()
        await self._parties.refresh(party)
        archived = at is not None
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=party.id,
            summary=f"{'Archived' if archived else 'Restored'} {party.legal_name}",
            changes={"archived_at": {"from": before, "to": jsonable(at)}},
        )
        await self._events.append(
            self._ctx,
            type="party.archived" if archived else "party.restored",
            subject_type=SUBJECT,
            subject_id=party.id,
            payload={"legal_name": party.legal_name},
        )

    # ---------------------------------------------------------------- addresses

    async def list_addresses(self, party_id: uuid.UUID) -> builtins.list[AddressRead]:
        await self._require(party_id)
        return [AddressRead.model_validate(a) for a in await self._addresses.for_party(party_id)]

    async def get_address(self, party_id: uuid.UUID, address_id: uuid.UUID) -> AddressRead:
        await self._require(party_id)
        address = await self._addresses.get_for_party(party_id, address_id)
        if address is None:
            raise NotFoundError("Address not found.", context={"address_id": str(address_id)})
        return AddressRead.model_validate(address)

    async def add_address(self, party_id: uuid.UUID, data: AddressCreate) -> AddressRead:
        await self._require(party_id, write=True)
        if data.is_default:
            await self._addresses.clear_default(party_id, data.kind)
        values = data.model_dump(mode="json")
        address = await self._addresses.add(
            PartyAddress(tenant_id=self._ctx.tenant_id, party_id=party_id, **values)
        )
        await self._record_child(
            party_id, "address added", _child_changes("address", address.id, {}, values)
        )
        return AddressRead.model_validate(address)

    async def update_address(
        self, party_id: uuid.UUID, address_id: uuid.UUID, data: AddressUpdate
    ) -> AddressRead:
        await self._require(party_id, write=True)
        address = await self._addresses.get_for_party(party_id, address_id)
        if address is None:
            raise NotFoundError("Address not found.", context={"address_id": str(address_id)})
        changes = data.model_dump(mode="json", exclude_unset=True)
        if changes.get("is_default"):
            await self._addresses.clear_default(party_id, changes.get("kind", address.kind))
        before = AddressRead.model_validate(address).model_dump(mode="json")
        for field, value in changes.items():
            setattr(address, field, value)
        await self._addresses.flush()
        after = AddressRead.model_validate(address).model_dump(mode="json")
        await self._record_child(
            party_id, "address updated", _child_changes("address", address.id, before, after)
        )
        return AddressRead.model_validate(address)

    async def delete_address(self, party_id: uuid.UUID, address_id: uuid.UUID) -> None:
        await self._require(party_id, write=True)
        address = await self._addresses.get_for_party(party_id, address_id)
        if address is None:
            raise NotFoundError("Address not found.", context={"address_id": str(address_id)})
        changes: dict[str, dict[str, Any]] = {}
        if address.is_default:
            # An archived address is nobody's default; another one can take its place.
            address.is_default = False
            changes[f"address.{address.id}.is_default"] = {"from": True, "to": False}
        address.archived_at = clock.now()
        await self._addresses.flush()
        changes[f"address.{address.id}.archived_at"] = {
            "from": None,
            "to": jsonable(address.archived_at),
        }
        await self._record_child(party_id, "address archived", changes)

    # ---------------------------------------------------------------- contacts

    async def list_contacts(self, party_id: uuid.UUID) -> builtins.list[ContactRead]:
        await self._require(party_id)
        return [ContactRead.model_validate(c) for c in await self._contacts.for_party(party_id)]

    async def get_contact(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> ContactRead:
        await self._require(party_id)
        contact = await self._contacts.get_for_party(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        return ContactRead.model_validate(contact)

    async def add_contact(self, party_id: uuid.UUID, data: ContactCreate) -> ContactRead:
        await self._require(party_id, write=True)
        if data.is_primary:
            await self._contacts.clear_primary(party_id)
        values = data.model_dump(mode="json")
        contact = await self._contacts.add(
            Contact(tenant_id=self._ctx.tenant_id, party_id=party_id, **values)
        )
        await self._record_child(
            party_id,
            f"contact {contact.name} added",
            _child_changes("contact", contact.id, {}, values),
        )
        return ContactRead.model_validate(contact)

    async def update_contact(
        self, party_id: uuid.UUID, contact_id: uuid.UUID, data: ContactUpdate
    ) -> ContactRead:
        await self._require(party_id, write=True)
        contact = await self._contacts.get_for_party(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        changes = data.model_dump(mode="json", exclude_unset=True)
        if changes.get("is_primary"):
            await self._contacts.clear_primary(party_id)
        before = ContactRead.model_validate(contact).model_dump(mode="json")
        for field, value in changes.items():
            setattr(contact, field, value)
        await self._contacts.flush()
        after = ContactRead.model_validate(contact).model_dump(mode="json")
        await self._record_child(
            party_id,
            f"contact {contact.name} updated",
            _child_changes("contact", contact.id, before, after),
        )
        return ContactRead.model_validate(contact)

    async def delete_contact(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> None:
        await self._require(party_id, write=True)
        contact = await self._contacts.get_for_party(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        changes: dict[str, dict[str, Any]] = {}
        if contact.is_primary:
            # An archived contact is not the primary one; restoring it doesn't make it so again.
            contact.is_primary = False
            changes[f"contact.{contact.id}.is_primary"] = {"from": True, "to": False}
        contact.archived_at = clock.now()
        await self._contacts.flush()
        changes[f"contact.{contact.id}.archived_at"] = {
            "from": None,
            "to": jsonable(contact.archived_at),
        }
        await self._record_child(party_id, f"contact {contact.name} archived", changes)
        await self._events.append(
            self._ctx,
            type="contact.archived",
            subject_type=SUBJECT,
            subject_id=party_id,
            payload={"contact_id": str(contact.id), "name": contact.name},
        )

    async def restore_contact(self, party_id: uuid.UUID, contact_id: uuid.UUID) -> ContactRead:
        ensure_can_see_archived(self._permissions, True)
        await self._require(party_id, write=True)
        contact = await self._contacts.get_archived(party_id, contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.", context={"contact_id": str(contact_id)})
        before = jsonable(contact.archived_at)
        contact.archived_at = None
        await self._contacts.flush()
        await self._record_child(
            party_id,
            f"contact {contact.name} restored",
            {f"contact.{contact.id}.archived_at": {"from": before, "to": None}},
        )
        await self._events.append(
            self._ctx,
            type="contact.restored",
            subject_type=SUBJECT,
            subject_id=party_id,
            payload={"contact_id": str(contact.id), "name": contact.name},
        )
        return ContactRead.model_validate(contact)

    # ---------------------------------------------------------------- helpers

    async def _check_payment_term(self, term_id: uuid.UUID | None) -> None:
        if term_id is None or self._payment_terms is None:
            return
        if await self._payment_terms.get_live(term_id) is None:
            raise UnprocessableError(
                copy.PAYMENT_TERMS["not_found"], details={"code": "payment_term_not_found"}
            )

    async def _require(
        self, party_id: uuid.UUID, *, lock: bool = False, write: bool = False
    ) -> Party:
        """The party (archived ones too: they stay readable); for a write, 409 when archived
        (restore it first, ADR 0074 §4)."""
        party = await (
            self._parties.get_for_update(party_id) if lock else self._parties.get(party_id)
        )
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        if write:
            ensure_not_merged(party)
            ensure_not_archived(party.archived_at)
        return party

    async def _record_child(
        self, party_id: uuid.UUID, summary: str, changes: dict[str, dict[str, Any]]
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=party_id,
            summary=summary[:1].upper() + summary[1:],
            changes=changes,
        )

    # --- #299 salesperson: an active member of the workspace; reads carry their name.

    def _members(self) -> MemberDirectory:
        return MemberDirectory(self._parties.db)

    async def _check_salesperson(self, user_id: uuid.UUID | None) -> None:
        if user_id is not None and user_id not in await self._members().by_ids([user_id]):
            raise UnprocessableError(
                copy.SALESPERSON["not_member"],
                details={"code": "salesperson_not_member", "field": "salesperson_user_id"},
            )

    async def _named(self, reads: builtins.list[PartyRead]) -> builtins.list[PartyRead]:
        """The salespeople's names in one lookup (none when no party has one)."""
        ids = list(dict.fromkeys(r.salesperson_user_id for r in reads if r.salesperson_user_id))
        if not ids:
            return reads
        members = await self._members().by_ids(ids)
        return [
            r.model_copy(update={"salesperson_name": m.full_name})
            if r.salesperson_user_id and (m := members.get(r.salesperson_user_id))
            else r
            for r in reads
        ]

    # --- end #299


def ensure_not_merged(party: Party) -> None:
    """A merged party is read-only for good: its writes go to the survivor (409, ADR 0131)."""
    if party.merged_into_id is not None:
        raise ConflictError(
            copy.PARTY_MERGE["merged"],
            details={"code": "party_merged", "merged_into_id": str(party.merged_into_id)},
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


def _child_changes(
    kind: str, child_id: uuid.UUID, before: dict[str, Any], after: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Field changes of an address or contact, keyed `<kind>.<id>.<field>` on the party."""
    fields = set(after) - {"id", "party_id", "archived_at"}
    return {f"{kind}.{child_id}.{k}": v for k, v in changes_between(before, after, fields).items()}
