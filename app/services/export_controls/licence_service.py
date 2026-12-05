"""Export licences and end-user statements (ECL-01, ECL-02; ADR 0284).

The register of licences a legal entity holds: individual, global or general (UK OGEL, India's
GAET), with validity, value and quantity caps, permitted countries, end users and items, and the
licence document. The regime must be stated, in force today, by a pack the workspace works with
(home, enabled destinations, the holder's country). What was drawn (`value_used`,
`quantity_used`) changes only through drawdowns (the checks ticket); a read shows the balance
(cap minus used) and a status computed from the dates and the balance. Signed end-user statements
attach to a licence as stored documents.

Licences belong to a legal entity: a member limited to some entities sees and changes only theirs
(ADR 0130). Every write is audited on the licence with an `export_licence.*` event.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.export_control_constants import LicenceKind
from app.core.http import ensure_version
from app.core.pagination import MAX_LIMIT, clamp_limit, encode_cursor
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.models.export_controls import EndUserStatement, ExportLicence
from app.models.tenant import Tenant
from app.packs.facts import ExportControlRegime
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.country_packs import WorkspaceCountryPackRepository
from app.repositories.document import DocumentRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.export_controls import (
    EndUserStatementRepository,
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from app.repositories.identity import TenantRepository
from app.repositories.quality import QualityLookups
from app.schemas.export_controls import (
    DrawdownRead,
    EndUserStatementRead,
    LicenceCreate,
    LicenceUpdate,
)
from app.schemas.export_controls import LicenceRead as LicenceRecord
from app.services.export_controls import (
    EndUserStatementCreate,
    EndUserStatementList,
    ExportLicencePage,
    ExportLicenceRead,
    ExportLicenceStatus,
    describe_regime,
    pack_codes,
    require_listed_code,
    require_regime,
)
from app.services.payments.money import fits_minor_unit
from app.services.payments_support import tenant_today
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "export_licence"

_FIELDS = (
    "entity_id",
    "regime",
    "authority",
    "number",
    "kind",
    "general_name",
    "valid_from",
    "valid_to",
    "currency",
    "value_cap",
    "quantity_cap",
    "quantity_unit",
    "countries",
    "end_users",
    "items",
    "document_id",
)
# Fields a PATCH may not clear (the columns are NOT NULL).
_REQUIRED = ("authority", "kind")
# Lists a PATCH clears to empty when sent as null.
_LISTS = ("countries", "end_users", "items")


def licence_status(row: ExportLicence, today: date) -> ExportLicenceStatus:
    """Not yet valid before `valid_from`, expired after `valid_to`, exhausted once what was drawn
    reaches a cap; otherwise valid. Dates win over the balance."""
    if row.valid_from is not None and today < row.valid_from:
        return ExportLicenceStatus.NOT_YET_VALID
    if row.valid_to is not None and today > row.valid_to:
        return ExportLicenceStatus.EXPIRED
    if row.value_cap is not None and row.value_used >= row.value_cap:
        return ExportLicenceStatus.EXHAUSTED
    if row.quantity_cap is not None and row.quantity_used >= row.quantity_cap:
        return ExportLicenceStatus.EXHAUSTED
    return ExportLicenceStatus.VALID


def regime_name(codes: Iterable[str], regime: str, on: date) -> str:
    """The regime's name for an audit summary, as on create; its code when no pack states it."""
    found = describe_regime(codes, regime, on)
    return found.name if found is not None else regime


def balance(cap: Decimal | None, used: Decimal) -> Decimal | None:
    return None if cap is None else cap - used


def matches(row: ExportLicence, q: str) -> bool:
    """`q` (case-insensitive) in the number, authority, general licence name, an end user's name
    or an item's code."""
    needle = q.casefold()
    texts: list[str] = [row.number, row.authority, row.general_name or ""]
    texts += [str(u.get("name") or "") for u in row.end_users or []]
    texts += [str(i.get("code") or "") for i in row.items or []]
    return any(needle in t.casefold() for t in texts)


@dataclass(frozen=True)
class ExportLicenceRepositories:
    licences: ExportLicenceRepository
    drawdowns: ExportLicenceDrawdownRepository
    statements: EndUserStatementRepository
    packs: WorkspaceCountryPackRepository
    tenants: TenantRepository
    entities: LegalEntityRepository
    documents: DocumentRepository
    lookups: QualityLookups
    audit: AuditRepository
    events: EventRepository


class ExportLicenceService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ExportLicenceRepositories,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._permissions = permissions

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        regime: str | None = None,
        valid_on: date | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ExportLicencePage:
        ensure_can_see_archived(self._permissions, include_archived)
        regime_key = regime.strip().upper() if regime and regime.strip() else None
        needle = q.strip() if q and q.strip() else None
        scope = self._ctx.entity_scope

        def keep(row: ExportLicence) -> bool:
            if scope is not None and row.entity_id not in scope:
                return False
            return needle is None or matches(row, needle)

        rows, next_cursor = await self._page(
            regime=regime_key,
            valid_on=valid_on,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
            keep=None if scope is None and needle is None else keep,
        )
        tenant = await self._tenant()
        return ExportLicencePage(
            items=await self._reads(rows, tenant_today(tenant)), next_cursor=next_cursor
        )

    async def get(self, licence_id: uuid.UUID) -> ExportLicenceRead:
        row = await self._licence(licence_id)
        return await self._read(row)

    async def list_statements(self, licence_id: uuid.UUID) -> EndUserStatementList:
        row = await self._licence(licence_id)
        by_licence = await self._r.statements.for_licences([row.id])
        return EndUserStatementList(
            items=[EndUserStatementRead.model_validate(s) for s in by_licence.get(row.id, [])]
        )

    # ---------------------------------------------------------------- writes

    async def create(self, data: LicenceCreate) -> ExportLicenceRead:
        tenant = await self._tenant()
        today = tenant_today(tenant)
        entity_id = data.entity_id or self._ctx.entity_id or await self._r.entities.current_id()
        entity = await self._r.entities.get_live(entity_id)
        if entity is None:
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["entity_not_found"],
                context={"entity_id": str(entity_id)},
                details={"code": "entity_not_found"},
            )
        self._ensure_in_scope(entity.id)
        codes = pack_codes(
            tenant.country if tenant else None, await self._r.packs.codes(), entity.country
        )
        regime = require_regime(codes, data.regime, today)
        # Two creates of one number wait for each other here, so the second gets 409
        # `licence_number_exists` rather than the unique index's generic conflict.
        await self._r.documents.lock_key(
            f"{self._ctx.tenant_id}:export_licence:{regime.code}:{data.number}"
        )
        if await self._r.licences.by_number(regime.code, data.number) is not None:
            raise self._number_exists(regime, data.number)
        values = data.model_dump(exclude={"entity_id", "regime"}, mode="python")
        values["kind"] = data.kind.value
        values["end_users"] = [u.model_dump(mode="json") for u in data.end_users]
        values["items"] = [i.model_dump(mode="json") for i in data.items]
        await self._check_values(regime, values, links=set(values))
        row = await self._r.licences.add(
            ExportLicence(
                tenant_id=self._ctx.tenant_id,
                entity_id=entity.id,
                regime=regime.code,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._r.licences.refresh(row)
        await self._record(
            row,
            action=AuditAction.CREATE,
            summary=copy.EXPORT_CONTROLS["licence_created"].format(
                regime=regime.name, number=row.number
            ),
            changes=changes_between({}, self._audit_view(row)),
            event="export_licence.created",
            payload=self._payload(row),
        )
        return await self._read(row)

    async def update(
        self, licence_id: uuid.UUID, data: LicenceUpdate, *, expected_version: int
    ) -> ExportLicenceRead:
        row = await self._licence(licence_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        sent = data.model_dump(exclude_unset=True, mode="python")
        for field in _REQUIRED:
            if field in sent and sent[field] is None:
                raise UnprocessableError(
                    copy.EXPORT_CONTROLS["value_required"].format(field=field),
                    details={"code": "value_required", "field": field},
                )
        if "kind" in sent:
            sent["kind"] = sent["kind"].value
        for field in _LISTS:
            if field in sent and sent[field] is None:
                sent[field] = []
        if sent.get("end_users"):
            sent["end_users"] = [u.model_dump(mode="json") for u in data.end_users or []]
        if sent.get("items"):
            sent["items"] = [i.model_dump(mode="json") for i in data.items or []]
        if "currency" in sent and sent["currency"] != row.currency and row.value_used > 0:
            raise self._unprocessable("currency_locked", "currency_locked")
        if (
            "quantity_unit" in sent
            and sent["quantity_unit"] != row.quantity_unit
            and row.quantity_used > 0
        ):
            raise self._unprocessable("unit_locked", "unit_locked")
        tenant = await self._tenant()
        entity = await self._r.entities.get(row.entity_id)
        codes = pack_codes(
            tenant.country if tenant else None,
            await self._r.packs.codes(),
            entity.country if entity else None,
        )
        # The regime identifies the licence: new item codes are checked against it, which needs
        # a pack of the workspace to state it today.
        regime = (
            require_regime(codes, row.regime, tenant_today(tenant)) if sent.get("items") else None
        )
        merged: dict[str, Any] = {f: sent[f] if f in sent else getattr(row, f) for f in _FIELDS}
        merged["value_used"] = row.value_used
        merged["quantity_used"] = row.quantity_used
        await self._check_values(regime, merged, links=set(sent))
        before = self._audit_view(row)
        for field, value in sent.items():
            setattr(row, field, value)
        diff = changes_between(before, self._audit_view(row))
        if not diff:
            return await self._read(row)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.licences.flush()
        await self._r.licences.refresh(row)
        await self._record(
            row,
            summary=copy.EXPORT_CONTROLS["licence_updated"].format(
                regime=regime_name(codes, row.regime, tenant_today(tenant)), number=row.number
            ),
            changes=diff,
            event="export_licence.changed",
            payload={**self._payload(row), "fields": sorted(diff)},
        )
        return await self._read(row)

    async def archive(self, licence_id: uuid.UUID, *, expected_version: int) -> None:
        row = await self._licence(licence_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        live = await self._r.drawdowns.for_licences([row.id], include_reversed=False)
        if live.get(row.id):
            raise ConflictError(
                copy.EXPORT_CONTROLS["licence_has_drawdowns"],
                context={"licence_id": str(row.id), "drawdowns": len(live[row.id])},
                details={"code": "licence_has_drawdowns"},
            )
        at = clock.now()
        row.archived_at = at
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.licences.flush()
        tenant = await self._tenant()
        entity = await self._r.entities.get(row.entity_id)
        codes = pack_codes(
            tenant.country if tenant else None,
            await self._r.packs.codes(),
            entity.country if entity else None,
        )
        await self._record(
            row,
            action=AuditAction.ARCHIVE,
            summary=copy.EXPORT_CONTROLS["licence_archived"].format(
                regime=regime_name(codes, row.regime, tenant_today(tenant)), number=row.number
            ),
            changes={"archived_at": {"from": None, "to": jsonable(at)}},
            event="export_licence.archived",
            payload=self._payload(row),
        )

    async def add_statement(
        self, licence_id: uuid.UUID, data: EndUserStatementCreate
    ) -> EndUserStatementRead:
        row = await self._licence(licence_id, lock=True)
        ensure_not_archived(row.archived_at)
        if data.signed_on and data.valid_to and data.valid_to < data.signed_on:
            raise self._unprocessable("statement_validity_order", "validity_order")
        party = (await self._r.lookups.parties([data.party_id])).get(data.party_id)
        if party is None:
            raise self._unprocessable("party_not_found", "party_not_found")
        await self._check_document(data.document_id)
        statement = await self._r.statements.add(
            EndUserStatement(
                tenant_id=self._ctx.tenant_id,
                licence_id=row.id,
                party_id=data.party_id,
                document_id=data.document_id,
                signed_on=data.signed_on,
                valid_to=data.valid_to,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.statements.refresh(statement)
        await self._record(
            row,
            summary=copy.EXPORT_CONTROLS["statement_added"].format(
                party=party.name, number=row.number
            ),
            changes={
                f"end_user_statement.{statement.id}.{k}": v
                for k, v in changes_between({}, self._statement_view(statement)).items()
            },
            event="export_licence.changed",
            payload={
                **self._payload(row),
                "change": "end_user_statement_added",
                "end_user_statement_id": str(statement.id),
            },
        )
        return EndUserStatementRead.model_validate(statement)

    async def archive_statement(self, licence_id: uuid.UUID, statement_id: uuid.UUID) -> None:
        row = await self._licence(licence_id, lock=True)
        statement = await self._r.statements.get(statement_id)
        if statement is None or statement.licence_id != row.id:
            raise NotFoundError(
                copy.EXPORT_CONTROLS["statement_not_found"],
                context={"statement_id": str(statement_id)},
            )
        ensure_not_archived(statement.archived_at)
        at = clock.now()
        statement.archived_at = at
        statement.updated_by = self._ctx.actor_id
        await self._r.statements.flush()
        party = (await self._r.lookups.parties([statement.party_id])).get(statement.party_id)
        await self._record(
            row,
            summary=copy.EXPORT_CONTROLS["statement_archived"].format(
                party=party.name if party else "", number=row.number
            ),
            changes={
                f"end_user_statement.{statement.id}.archived_at": {
                    "from": None,
                    "to": jsonable(at),
                }
            },
            event="export_licence.changed",
            payload={
                **self._payload(row),
                "change": "end_user_statement_archived",
                "end_user_statement_id": str(statement.id),
            },
        )

    # ---------------------------------------------------------------- checks

    async def _check_values(
        self, regime: ExportControlRegime | None, values: dict[str, Any], *, links: set[str]
    ) -> None:
        """What the schema can't see on its own: the merged record's consistency, the cap in its
        currency's minor units and, for the fields in `links` (those sent), item codes against the
        regime and that the products, parties and document they name exist."""
        get = values.get
        if get("kind") == LicenceKind.GENERAL.value and not get("general_name"):
            raise self._unprocessable("general_name_required", "general_name_required")
        valid_from, valid_to = get("valid_from"), get("valid_to")
        if valid_from is not None and valid_to is not None and valid_to < valid_from:
            raise self._unprocessable("validity_order", "validity_order")
        currency = get("currency")
        if currency is None and (get("value_cap") is not None or (get("value_used") or 0) > 0):
            raise self._unprocessable("value_cap_currency", "value_cap_currency")
        if get("quantity_unit") is None and (
            get("quantity_cap") is not None or (get("quantity_used") or 0) > 0
        ):
            raise self._unprocessable("quantity_cap_unit", "quantity_cap_unit")
        cap = get("value_cap")
        if cap is not None and currency is not None and not fits_minor_unit(cap, currency):
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["amount_precision"].format(currency=currency),
                details={"code": "amount_precision", "field": "value_cap"},
            )
        items: list[dict[str, Any]] = list(get("items") or []) if "items" in links else []
        if regime is not None:
            for item in items:
                if item.get("code"):
                    require_listed_code(regime, str(item["code"]))
        products = {uuid.UUID(str(i["product_id"])) for i in items if i.get("product_id")}
        if products and len(await self._r.lookups.products(list(products))) != len(products):
            raise self._unprocessable("product_not_found", "product_not_found")
        users: list[dict[str, Any]] = list(get("end_users") or []) if "end_users" in links else []
        parties = {uuid.UUID(str(u["party_id"])) for u in users if u.get("party_id")}
        if parties and len(await self._r.lookups.parties(list(parties))) != len(parties):
            raise self._unprocessable("party_not_found", "party_not_found")
        document_id = get("document_id")
        if "document_id" in links and document_id is not None:
            await self._check_document(document_id)

    async def _check_document(self, document_id: uuid.UUID) -> None:
        doc = await self._r.documents.get_doc(document_id)
        if doc is None or doc.archived_at is not None:
            raise UnprocessableError(
                copy.EXPORT_CONTROLS["document_not_found"],
                context={"document_id": str(document_id)},
                details={"code": "document_not_found"},
            )

    def _ensure_in_scope(self, entity_id: uuid.UUID) -> None:
        scope = self._ctx.entity_scope
        if scope is not None and entity_id not in scope:
            raise EntityForbiddenError(entity_id)

    # ---------------------------------------------------------------- helpers

    async def _page(
        self,
        *,
        regime: str | None,
        valid_on: date | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
        keep: Callable[[ExportLicence], bool] | None,
    ) -> tuple[builtins.list[ExportLicence], str | None]:
        """One page of licences. With a filter the repository can't apply in SQL (`q`, a member's
        entity scope), it walks the repository's pages and keeps the matches; the next cursor is
        the last kept row's position in the same (created_at, id) descending order."""
        if keep is None:
            return await self._r.licences.search(
                regime=regime,
                valid_on=valid_on,
                include_archived=include_archived,
                cursor=cursor,
                limit=limit,
            )
        size = clamp_limit(limit)
        kept: builtins.list[ExportLicence] = []
        after = cursor
        while True:
            rows, after = await self._r.licences.search(
                regime=regime,
                valid_on=valid_on,
                include_archived=include_archived,
                cursor=after,
                limit=MAX_LIMIT,
            )
            for row in rows:
                if not keep(row):
                    continue
                kept.append(row)
                if len(kept) > size:
                    last = kept[size - 1]
                    return kept[:size], encode_cursor((last.created_at, last.id))
            if after is None:
                return kept, None

    async def _tenant(self) -> Tenant | None:
        return await self._r.tenants.get(self._ctx.tenant_id)

    async def _licence(self, licence_id: uuid.UUID, *, lock: bool = False) -> ExportLicence:
        row = await self._r.licences.get_one(licence_id, lock=lock)
        scope = self._ctx.entity_scope
        if row is None or (scope is not None and row.entity_id not in scope):
            raise NotFoundError(
                copy.EXPORT_CONTROLS["licence_not_found"],
                context={"licence_id": str(licence_id)},
            )
        return row

    async def _read(self, row: ExportLicence) -> ExportLicenceRead:
        tenant = await self._tenant()
        return (await self._reads([row], tenant_today(tenant)))[0]

    async def _reads(
        self, rows: Iterable[ExportLicence], today: date
    ) -> builtins.list[ExportLicenceRead]:
        rows = list(rows)
        drawdowns = await self._r.drawdowns.for_licences([r.id for r in rows])
        return [
            ExportLicenceRead(
                **LicenceRecord.model_validate(r).model_dump(),
                value_balance=balance(r.value_cap, r.value_used),
                quantity_balance=balance(r.quantity_cap, r.quantity_used),
                status=licence_status(r, today),
                drawdowns=[DrawdownRead.model_validate(d) for d in drawdowns.get(r.id, [])],
            )
            for r in rows
        ]

    async def _record(
        self,
        row: ExportLicence,
        *,
        summary: str,
        changes: dict[str, Any] | None,
        event: str,
        payload: dict[str, Any],
        action: AuditAction = AuditAction.UPDATE,
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=summary[:500],
            changes=changes or None,
        )
        await self._r.events.append(
            self._ctx, type=event, subject_type=SUBJECT, subject_id=row.id, payload=payload
        )

    @staticmethod
    def _number_exists(regime: ExportControlRegime, number: str) -> ConflictError:
        return ConflictError(
            copy.EXPORT_CONTROLS["licence_number_exists"].format(regime=regime.name, number=number),
            context={"regime": regime.code, "number": number},
            details={"code": "licence_number_exists"},
        )

    @staticmethod
    def _unprocessable(message: str, code: str) -> UnprocessableError:
        return UnprocessableError(copy.EXPORT_CONTROLS[message], details={"code": code})

    @staticmethod
    def _payload(row: ExportLicence) -> dict[str, Any]:
        return {
            "licence_id": str(row.id),
            "regime": row.regime,
            "number": row.number,
            "entity_id": str(row.entity_id),
        }

    @staticmethod
    def _audit_view(row: ExportLicence) -> dict[str, Any]:
        return {f: jsonable(getattr(row, f)) for f in _FIELDS}

    @staticmethod
    def _statement_view(row: EndUserStatement) -> dict[str, Any]:
        return {
            f: jsonable(getattr(row, f))
            for f in ("party_id", "document_id", "signed_on", "valid_to")
        }
