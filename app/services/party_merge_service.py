"""Merge a duplicate party into the survivor (PTY-09; ADR 0131).

Preview first, then merge in one transaction: field choices, conflicts resolved (primary
contact, default addresses, duplicate document rules and price-list links, identical bank
accounts, overlapping credit limits), every reference re-pointed, the duplicate archived with a
redirect, an audit trail on both and a `party_merges` record. Verified bank details never move
silently: the caller must ask for re-verification.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import clock, copy
from app.core.access_constants import BankVerificationStatus
from app.core.constants import AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.masters_constants import MERGE_FIELDS, MergeFieldChoice
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.party import Party
from app.models.party_bank import PartyBankAccount
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party_merge import PartyMergeRepository
from app.schemas.party import PartyRead
from app.schemas.party_merge import (
    MergeConflict,
    MergeField,
    MergeMove,
    MergePreview,
    MergeRequest,
    MergeResult,
)
from app.services.record_support import jsonable

SUBJECT = "party"


def _union(a: builtins.list[Any], b: builtins.list[Any]) -> builtins.list[Any]:
    out: builtins.list[Any] = []
    for item in [*a, *b]:
        if item not in out:
            out.append(item)
    return out


def _bank_key(account: PartyBankAccount) -> tuple[str, str] | None:
    number = (account.iban or account.account_number or "").replace(" ", "").upper()
    return (account.currency, number) if number else None


class _Plan:
    """What the merge will do: field values, conflict resolutions, verified accounts."""

    def __init__(self) -> None:
        self.fields: builtins.list[MergeField] = []
        self.values: dict[str, Any] = {}
        self.conflicts: builtins.list[MergeConflict] = []
        self.unset_primary: builtins.list[Any] = []
        self.unset_default_addresses: builtins.list[Any] = []
        self.archive_rules: builtins.list[Any] = []
        self.archive_limits: builtins.list[Any] = []
        self.drop_price_links: builtins.list[uuid.UUID] = []
        self.archive_accounts: builtins.list[PartyBankAccount] = []
        self.unset_default_accounts: builtins.list[PartyBankAccount] = []
        self.reverify: builtins.list[PartyBankAccount] = []
        self.blockers: builtins.list[str] = []

    def conflict(self, code: str, **params: str) -> None:
        self.conflicts.append(
            MergeConflict(code=code, message=copy.PARTY_MERGE[f"conflict_{code}"].format(**params))
        )


class PartyMergeService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        merges: PartyMergeRepository,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._merges = merges
        self._audit = audit
        self._events = events
        self._permissions = permissions

    async def preview(
        self,
        source_id: uuid.UUID,
        target_id: uuid.UUID,
        *,
        fields: dict[str, MergeFieldChoice] | None = None,
    ) -> MergePreview:
        self._ensure_allowed()
        source, target = await self._pair(source_id, target_id, lock=False)
        plan = await self._plan(source, target, fields or {})
        if plan.reverify:
            plan.blockers.append("bank_reverification_required")
        counts = await self._merges.count_references(source.id)
        return MergePreview(
            source=PartyRead.model_validate(source),
            target=PartyRead.model_validate(target),
            fields=plan.fields,
            moves=_moves(counts),
            conflicts=plan.conflicts,
            bank_accounts_to_reverify=len(plan.reverify),
            blockers=plan.blockers,
        )

    async def merge(self, source_id: uuid.UUID, data: MergeRequest) -> MergeResult:
        self._ensure_allowed()
        source, target = await self._pair(source_id, data.into_party_id, lock=True)
        plan = await self._plan(source, target, data.fields)
        if plan.reverify and not data.reverify_bank_accounts:
            raise ConflictError(
                copy.PARTY_MERGE["bank_reverify"].format(
                    count=len(plan.reverify), target=target.legal_name
                ),
                details={
                    "code": "bank_reverification_required",
                    "bank_account_ids": [str(a.id) for a in plan.reverify],
                },
            )
        now = clock.now()
        target_before = PartyRead.model_validate(target).model_dump(mode="json")
        # 1. Resolve the conflicts on the duplicate's own rows, then move everything.
        for contact in plan.unset_primary:
            contact.is_primary = False
        for address in plan.unset_default_addresses:
            address.is_default = False
        for rule in plan.archive_rules:
            rule.archived_at = now
        for limit in plan.archive_limits:
            limit.archived_at = now
            limit.version += 1
        for account in plan.archive_accounts:
            account.archived_at = now
            account.is_default = False
            account.version += 1
        for account in plan.unset_default_accounts:
            account.is_default = False
        for account in plan.reverify:
            account.verification_status = BankVerificationStatus.UNVERIFIED.value
            account.verified_by = None
            account.verified_at = None
            account.verification_method = None
            account.verification_note = None
            account.details_changed_by = self._ctx.actor_id or account.details_changed_by
            account.details_changed_at = now
            account.version += 1
        await self._merges.flush()
        await self._merges.delete_price_list_links(plan.drop_price_links)
        await self._merges.archive_duplicate_file_links(source.id, target.id, now)
        moved = await self._merges.repoint(source.id, target.id)
        # 2. The survivor takes the chosen values and the union of roles, domains and tax ids.
        for field, value in plan.values.items():
            setattr(target, field, value)
        target.version += 1
        target.updated_by = self._ctx.actor_id
        source.archived_at = now
        source.merged_into_id = target.id
        source.merged_at = now
        source.version += 1
        source.updated_by = self._ctx.actor_id
        await self._merges.flush()
        await self._merges.refresh_party(target)
        await self._merges.refresh_party(source)
        conflicts = [c.model_dump() for c in plan.conflicts]
        choices = {k: v.value for k, v in data.fields.items()}
        record = await self._merges.record(
            tenant_id=self._ctx.tenant_id,
            source=source.id,
            target=target.id,
            actor=self._ctx.actor_id,
            at=now,
            field_choices=choices,
            moved=moved,
            conflicts=conflicts,
        )
        target_after = PartyRead.model_validate(target).model_dump(mode="json")
        changes = {
            k: {"from": target_before.get(k), "to": target_after.get(k)}
            for k in plan.values
            if target_before.get(k) != target_after.get(k)
        }
        changes["merged_from"] = {"from": None, "to": str(source.id)}
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=target.id,
            summary=copy.PARTY_MERGE["summary_target"].format(source=source.legal_name)[:500],
            changes=changes,
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=source.id,
            summary=copy.PARTY_MERGE["summary_source"].format(target=target.legal_name)[:500],
            changes={
                "merged_into_id": {"from": None, "to": str(target.id)},
                "archived_at": {"from": None, "to": jsonable(now)},
                "moved": {"from": None, "to": moved},
            },
        )
        await self._events.append(
            self._ctx,
            type="party.merged",
            subject_type=SUBJECT,
            subject_id=target.id,
            payload={
                "source_party_id": str(source.id),
                "source_name": source.legal_name,
                "merge_id": str(record.id),
            },
        )
        return MergeResult(
            merge_id=record.id,
            source_party_id=source.id,
            target=PartyRead.model_validate(target),
            merged_at=now,
            moves=_moves(moved),
            conflicts=plan.conflicts,
        )

    # ---------------------------------------------------------------- the plan

    async def _plan(
        self, source: Party, target: Party, choices: dict[str, MergeFieldChoice]
    ) -> _Plan:
        unknown = sorted(set(choices) - set(MERGE_FIELDS))
        if unknown:
            raise UnprocessableError(
                copy.PARTY_MERGE["field_unknown"].format(fields=", ".join(unknown)),
                details={"code": "merge_field_unknown", "fields": unknown},
            )
        plan = _Plan()
        for field in MERGE_FIELDS:
            mine, theirs = getattr(target, field), getattr(source, field)
            choice = choices.get(field)
            if choice is MergeFieldChoice.SOURCE or (
                mine is None and theirs is not None and choice is None
            ):
                result, taken, note = theirs, MergeFieldChoice.SOURCE, "field_note_source"
            else:
                result, taken, note = mine, MergeFieldChoice.TARGET, "field_note_target"
            if (
                field == "payment_term_id"
                and result is not None
                and result != mine
                and not await self._merges.payment_term_live(result)
            ):
                result, taken, note = mine, MergeFieldChoice.TARGET, "field_note_target"
            if result != mine:
                plan.values[field] = result
            plan.fields.append(
                MergeField(
                    field=field,
                    source=jsonable(theirs),
                    target=jsonable(mine),
                    result=jsonable(result),
                    taken_from=taken,
                    note=copy.PARTY_MERGE[note],
                )
            )
        for field in ("roles", "email_domains", "tax_ids"):
            merged = _union(list(getattr(target, field)), list(getattr(source, field)))
            if merged != list(getattr(target, field)):
                plan.values[field] = merged
            plan.fields.append(
                MergeField(
                    field=field,
                    source=jsonable(getattr(source, field)),
                    target=jsonable(getattr(target, field)),
                    result=jsonable(merged),
                    taken_from=None,
                    note=copy.PARTY_MERGE["field_note_union"],
                )
            )
        await self._plan_children(source, target, plan)
        return plan

    async def _plan_children(self, source: Party, target: Party, plan: _Plan) -> None:
        if any(c.is_primary for c in await self._merges.contacts(target.id)):
            for contact in await self._merges.contacts(source.id):
                if contact.is_primary:
                    plan.unset_primary.append(contact)
                    plan.conflict("primary_contact", name=contact.name)
        defaults = {a.kind for a in await self._merges.addresses(target.id) if a.is_default}
        for address in await self._merges.addresses(source.id):
            if address.is_default and address.kind in defaults:
                plan.unset_default_addresses.append(address)
                plan.conflict("default_address", kind=address.kind)
        rules = {r.document_type_code for r in await self._merges.document_rules(target.id)}
        for rule in await self._merges.document_rules(source.id):
            if rule.document_type_code in rules:
                plan.archive_rules.append(rule)
                plan.conflict("document_rule", type=rule.document_type_code)
        target_limits = await self._merges.credit_limits(target.id)
        for limit in await self._merges.credit_limits(source.id):
            if any(
                t.source == limit.source
                and (
                    t.valid_to is None or limit.valid_from is None or limit.valid_from <= t.valid_to
                )
                and (
                    limit.valid_to is None or t.valid_from is None or t.valid_from <= limit.valid_to
                )
                for t in target_limits
            ):
                plan.archive_limits.append(limit)
                plan.conflict(
                    "credit_limit",
                    source=copy.CREDIT_SOURCE_LABELS.get(limit.source, limit.source).lower(),
                )
        if files := await self._merges.duplicate_file_links(source.id, target.id):
            plan.conflict("file_link", count=str(files))
        linked = {link.price_list_id for link, _ in await self._merges.price_list_links(target.id)}
        for link, ref in await self._merges.price_list_links(source.id):
            if link.price_list_id in linked:
                plan.drop_price_links.append(link.id)
                plan.conflict("price_list", ref=ref)
        target_accounts = await self._merges.bank_accounts(target.id)
        known = {k for a in target_accounts if (k := _bank_key(a)) is not None}
        default_currencies = {a.currency for a in target_accounts if a.is_default}
        for account in await self._merges.bank_accounts(source.id):
            key = _bank_key(account)
            if key is not None and key in known:
                plan.archive_accounts.append(account)
                plan.conflict("bank_duplicate", label=account.label)
                continue
            if account.is_default and account.currency in default_currencies:
                plan.unset_default_accounts.append(account)
            if account.verification_status == BankVerificationStatus.VERIFIED.value:
                plan.reverify.append(account)
                plan.conflict("bank_reverify", label=account.label)

    # ---------------------------------------------------------------- checks

    def _ensure_allowed(self) -> None:
        if Permission.RECORDS_ARCHIVED not in self._permissions:
            raise PermissionDeniedError(
                copy.ARCHIVE["admins_only"], details={"code": "merge_admins_only"}
            )
        if self._ctx.entity_scope is not None:
            raise PermissionDeniedError(
                copy.ENTITIES["restricted"], details={"code": "entity_restricted"}
            )

    async def _pair(
        self, source_id: uuid.UUID, target_id: uuid.UUID, *, lock: bool
    ) -> tuple[Party, Party]:
        if source_id == target_id:
            raise UnprocessableError(copy.PARTY_MERGE["same"], details={"code": "merge_same"})
        if lock:
            pair = await self._merges.lock_pair(source_id, target_id)
        else:
            pair = await self._merges.parties(source_id, target_id)
        source, target = pair.get(source_id), pair.get(target_id)
        if source is None or target is None:
            raise NotFoundError("Party not found.", context={"party_id": str(source_id)})
        for party in (source, target):
            if party.merged_into_id is not None:
                raise ConflictError(
                    copy.PARTY_MERGE["merged"],
                    details={"code": "party_merged", "merged_into_id": str(party.merged_into_id)},
                )
            if party.archived_at is not None:
                raise ConflictError(
                    copy.PARTY_MERGE["archived"], details={"code": "subject_archived"}
                )
        if (
            await self._merges.entity_of_party(source.id) is not None
            and await self._merges.entity_of_party(target.id) is not None
        ):
            raise ConflictError(copy.PARTY_MERGE["entities"], details={"code": "merge_entities"})
        return source, target


def _moves(counts: dict[str, int]) -> builtins.list[MergeMove]:
    out = []
    for key, count in sorted(counts.items()):
        table, column = key.split(".", 1)
        out.append(
            MergeMove(
                table=table,
                column=column,
                label=copy.MERGE_MOVE_LABELS.get(table, table.replace("_", " ").capitalize()),
                count=count,
            )
        )
    return out
