"""Buyer variants (ADR 0358): a buyer's own choices for one document type, stored once so every
document generated for that buyer follows them. This service stores them; compose applies them in
the next ticket.

Order of answers on a write: role (403, router), the variant in this workspace (404), then the
version (412/428). Archived variants are gone for writes (404). Wording is plain text that later
reaches the Jinja sandbox, so template syntax is refused on the way in.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any

from app.core import clock, copy
from app.core.compose_constants import ComposeDocType
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.template_buyer_variant import TemplateBuyerVariant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.compose import DocumentTemplateRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import PartyRepository
from app.repositories.template_buyer_variant import (
    TemplateBuyerVariantRepository,
    VariantRow,
)
from app.schemas.template_buyer_variant import (
    OPTION_DEFAULTS,
    WORDING_MAX,
    WORDING_SLOTS,
    TemplateVariantCreate,
    TemplateVariantRead,
    TemplateVariantUpdate,
    VariantOptions,
    VariantWording,
)
from app.services.compose import labels as catalog
from app.services.record_support import ensure_can_see_archived

SUBJECT = "template_buyer_variant"
BUYER_ROLES = frozenset({PartyRole.CUSTOMER.value, PartyRole.CONSIGNEE.value})
_LOCALE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
# Jinja statement, expression and comment openers; wording reaches the sandbox later.
_SYNTAX = ("{{", "{%", "{#")


def check_wording(wording: Mapping[str, str | None]) -> dict[str, str]:
    """The slots that are set, cleaned; 422 `variant_wording_invalid` on template syntax or a slot
    over the limit. Empty text clears a slot."""
    out: dict[str, str] = {}
    for slot in WORDING_SLOTS:
        raw = wording.get(slot)
        if raw is None:
            continue
        text = raw.strip()
        problem = None
        if len(text) > WORDING_MAX:
            problem = copy.TEMPLATE_BUYER_VARIANTS["wording_too_long"].format(limit=WORDING_MAX)
        elif any(token in text for token in _SYNTAX):
            problem = copy.TEMPLATE_BUYER_VARIANTS["wording_syntax"]
        if problem:
            raise UnprocessableError(
                copy.TEMPLATE_BUYER_VARIANTS["wording_invalid"].format(slot=slot, problem=problem),
                details={"code": "variant_wording_invalid", "slot": slot},
            )
        if text:
            out[slot] = text
    return out


def check_locale(locale: str) -> str:
    """The locale as given when compose has labels for it, else 422 `language_unavailable`."""
    code = locale.strip()
    if not _LOCALE.match(code) or catalog.supported(code) is None:
        available = list(catalog.available_languages())
        raise UnprocessableError(
            copy.COMPOSE["language_unavailable"].format(
                language=code, available=", ".join(available)
            ),
            details={"code": "language_unavailable", "available": available},
        )
    return code


class TemplateBuyerVariantService:
    def __init__(
        self,
        ctx: TenantContext,
        variants: TemplateBuyerVariantRepository,
        parties: PartyRepository,
        templates: DocumentTemplateRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        permissions: frozenset[Permission],
    ) -> None:
        self._ctx = ctx
        self._variants = variants
        self._parties = parties
        self._templates = templates
        self._tenants = tenants
        self._audit = audit
        self._events = events
        self._permissions = permissions

    async def list(
        self, doc_type: ComposeDocType, *, party_id: uuid.UUID | None, include_archived: bool
    ) -> list[TemplateVariantRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows = await self._variants.search(
            doc_type.value, party_id=party_id, include_archived=include_archived
        )
        return [_read(r) for r in rows]

    async def get_by_id(self, variant_id: uuid.UUID) -> TemplateVariantRead:
        row = await self._variants.get(variant_id)
        if row is None:
            raise NotFoundError(copy.TEMPLATE_BUYER_VARIANTS["not_found"])
        return _read(await self._variants.row(row))

    async def create(
        self, doc_type: ComposeDocType, data: TemplateVariantCreate
    ) -> TemplateVariantRead:
        party = await self._parties.get_live(data.party_id)
        if party is None or not BUYER_ROLES.intersection(party.roles):
            raise UnprocessableError(
                copy.TEMPLATE_BUYER_VARIANTS["party_invalid"],
                details={"code": "variant_party_invalid", "party_id": str(data.party_id)},
            )
        wording = check_wording(data.wording.model_dump() if data.wording else {})
        locale = (
            check_locale(data.locale)
            if data.locale is not None
            else await self._default_locale(party.language)
        )
        await self._check_template(doc_type, data.template_id)
        options = _merged_options(
            dict(OPTION_DEFAULTS),
            data.options.model_dump(exclude_none=True) if data.options else {},
        )
        if await self._variants.find_live(doc_type.value, party.id) is not None:
            raise _exists()
        created = await self._variants.try_add(
            TemplateBuyerVariant(
                tenant_id=self._ctx.tenant_id,
                document_type_code=doc_type.value,
                party_id=party.id,
                locale=locale,
                template_id=data.template_id,
                options=options,
                wording=wording,
                notes=data.notes,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if created is None:
            raise _exists()
        await self._variants.refresh(created)
        read = _read(await self._variants.row(created))
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=created.id,
            summary=f"Added {doc_type.value} variant for {read.party_name}"[:500],
            changes=changes_between({}, _facts(created), fields=set(_facts(created))),
        )
        await self._events.append(
            self._ctx,
            type="template_buyer_variant.created",
            subject_type=SUBJECT,
            subject_id=created.id,
            payload={
                "document_type_code": doc_type.value,
                "party_id": str(party.id),
                "locale": locale,
            },
        )
        return read

    async def update(
        self,
        doc_type: ComposeDocType,
        variant_id: uuid.UUID,
        data: TemplateVariantUpdate,
        *,
        expected_version: int,
    ) -> TemplateVariantRead:
        row = await self._require(doc_type, variant_id, lock=True)
        ensure_version(expected_version, row.version)
        sent = data.model_fields_set
        before = _facts(row)
        # A locale sent as null keeps the current one (the column is never empty).
        if "locale" in sent and data.locale is not None:
            row.locale = check_locale(data.locale)
        if "template_id" in sent:
            await self._check_template(doc_type, data.template_id)
            row.template_id = data.template_id
        if data.options is not None:
            row.options = _merged_options(
                dict(row.options), data.options.model_dump(exclude_none=True)
            )
        if data.wording is not None:
            raw = data.wording.model_dump()
            merged = dict(row.wording)
            for slot in data.wording.model_fields_set:
                cleaned = check_wording({slot: raw[slot]}).get(slot)
                if cleaned is None:  # null or empty text removes the slot
                    merged.pop(slot, None)
                else:
                    merged[slot] = cleaned
            row.wording = merged
        if "notes" in sent:
            row.notes = data.notes
        diff = changes_between(before, _facts(row))
        if diff:
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._variants.flush()
            await self._variants.refresh(row)
        read = _read(await self._variants.row(row))
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=row.id,
                summary=f"Changed {doc_type.value} variant for {read.party_name}"[:500],
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="template_buyer_variant.updated",
                subject_type=SUBJECT,
                subject_id=row.id,
                payload={"document_type_code": doc_type.value, "fields": sorted(diff)},
            )
        return read

    async def archive(
        self, doc_type: ComposeDocType, variant_id: uuid.UUID, *, expected_version: int
    ) -> None:
        row = await self._require(doc_type, variant_id, lock=True)
        ensure_version(expected_version, row.version)
        row.archived_at = clock.now()
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._variants.flush()
        loaded = await self._variants.row(row)
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=f"Archived {doc_type.value} variant for {loaded.party_name}"[:500],
            changes={"archived_at": {"from": None, "to": row.archived_at.isoformat()}},
        )
        await self._events.append(
            self._ctx,
            type="template_buyer_variant.archived",
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={"document_type_code": doc_type.value, "party_id": str(row.party_id)},
        )

    async def _require(
        self, doc_type: ComposeDocType, variant_id: uuid.UUID, *, lock: bool = False
    ) -> TemplateBuyerVariant:
        row = await self._variants.get_live(variant_id, lock=lock)
        if row is None or row.document_type_code != doc_type.value:
            raise NotFoundError(copy.TEMPLATE_BUYER_VARIANTS["not_found"])
        return row

    async def _check_template(
        self, doc_type: ComposeDocType, template_id: uuid.UUID | None
    ) -> None:
        if template_id is None:
            return
        template = await self._templates.get_live(template_id)
        if template is None or template.document_type_code != doc_type.value:
            raise UnprocessableError(
                copy.TEMPLATE_BUYER_VARIANTS["template_mismatch"].format(doc_type=doc_type.value),
                details={"code": "variant_template_mismatch", "template_id": str(template_id)},
            )

    async def _default_locale(self, party_language: str | None) -> str:
        """The buyer's language, else the workspace's, when compose can print it; otherwise the
        catalog default (the party's language is free text, so it isn't an error)."""
        tenant = await self._tenants.get(self._ctx.tenant_id)
        for candidate in (party_language, tenant.locale if tenant else None):
            code = (candidate or "").strip()
            if _LOCALE.match(code) and catalog.supported(code):
                return code
            if catalog.supported(code[:2].lower()):
                return code[:2].lower()
        return catalog.DEFAULT_LANGUAGE


def _exists() -> ConflictError:
    return ConflictError(copy.TEMPLATE_BUYER_VARIANTS["exists"], details={"code": "variant_exists"})


def _merged_options(base: dict[str, Any], over: Mapping[str, bool]) -> dict[str, Any]:
    return {
        key: bool(over.get(key, base.get(key, default))) for key, default in OPTION_DEFAULTS.items()
    }


def _facts(row: TemplateBuyerVariant) -> dict[str, Any]:
    return {
        "locale": row.locale,
        "template_id": str(row.template_id) if row.template_id else None,
        "options": dict(row.options),
        "wording": dict(row.wording),
        "notes": row.notes,
        "archived_at": row.archived_at.isoformat() if row.archived_at else None,
    }


def _read(found: VariantRow) -> TemplateVariantRead:
    v = found.variant
    return TemplateVariantRead(
        id=v.id,
        document_type_code=ComposeDocType(v.document_type_code),
        party_id=v.party_id,
        party_name=found.party_name,
        party_country=found.party_country,
        locale=v.locale,
        template_id=v.template_id,
        options=VariantOptions(
            **{k: bool(v.options.get(k, d)) for k, d in OPTION_DEFAULTS.items()}
        ),
        wording=VariantWording(**{k: v.wording.get(k) for k in WORDING_SLOTS}),
        notes=v.notes,
        version=v.version,
        created_at=v.created_at,
        updated_at=v.updated_at,
        archived_at=v.archived_at,
    )
