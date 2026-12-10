"""Leads from websites and B2B marketplaces become enquiries (ticket #316).

`POST /api/v1/lead-intake/{source_token}` has no user auth. The token in the path finds the
workspace through `tenant_for_lead_source` (a SECURITY DEFINER lookup that returns a tenant id and
nothing else, the webhook pattern of `webhook_service`); everything after that runs in the
tenant's own RLS transaction: the source must be live and enabled (else 404), the delivery must be
signed with the source's secret (`X-EximFlow-Signature: sha256=<hex HMAC-SHA256 of the raw
body>`) unless the source is in `token` mode, then the body (JSON or form-encoded) is mapped
through the source's `field_map` into a lead block.

The lead is untrusted content (hard rule 3): it is stored as data on an enquiry with no customer,
never used to create or match a party and never answered. A member converts it by choosing the
customer through the normal enquiry update. The same lead arriving again (same source and source
reference, or the same email and product text within 14 days) only counts a duplicate on the
enquiry it made. Every accepted lead notifies the source's default owner in the app (rule
`lead.received` in `notification_rules`).

The `leads` import kind writes through `LeadEnquiries` with the same de-duplication keys.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl

from app.core import clock, copy
from app.core.constants import ActorType
from app.core.exceptions import BadRequestError, NotFoundError, UnauthorizedError
from app.core.logging import get_logger
from app.core.order_constants import (
    LEAD_DUPLICATE_WINDOW_DAYS,
    LEAD_URL_KEY_PREFIX,
    LeadAuthMode,
    LeadField,
    LeadFieldMapPreset,
    LeadIntakeStatus,
    LeadSourceKind,
    RequirementSource,
)
from app.core.tenancy import TenantContext
from app.db.field_encryption import FieldDecryptionError, get_field_cipher, value_aad
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.lead_source import LeadSource
from app.models.orders import Requirement
from app.repositories.activity import EventRepository
from app.repositories.lead_source import LeadKey, LeadSourceRepository
from app.repositories.records import MemberDirectory
from app.schemas.lead_source import LEAD_LIMITS, LeadBlock
from app.schemas.orders import RequirementCreate
from app.services.inbound_parking import park_lead, workspace_hold
from app.services.intake.wiring import requirement_service
from app.services.requirement_service import RequirementService

log = get_logger("lead_intake")

LEAD_RECEIVED_EVENT = "lead.received"
LEAD_DUPLICATE_EVENT = "requirement.lead_duplicate"
_TOKEN = re.compile(rf"^{LEAD_URL_KEY_PREFIX}[A-Za-z0-9_-]{{20,60}}$")
_SPACES = re.compile(r"\s+")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Our field -> the sender's key. The generic preset is what a website form posts.
GENERIC_FIELD_MAP: dict[LeadField, str] = {
    LeadField.CONTACT_NAME: "name",
    LeadField.COMPANY: "company",
    LeadField.EMAIL: "email",
    LeadField.PHONE: "phone",
    LeadField.COUNTRY: "country",
    LeadField.MESSAGE: "message",
    LeadField.PRODUCT: "product",
    LeadField.QUANTITY: "quantity",
    LeadField.SOURCE_REF: "id",
}
# IndiaMART Lead Manager CRM Push API: one lead per POST, `{CODE, STATUS, RESPONSE: {...}}`;
# UNIQUE_QUERY_ID is the id IndiaMART says to de-duplicate on. Field names from
# help.indiamart.com "Integration of IndiaMART's Lead Manager CRM Push API with Third Party CRMs"
# (read 2026-12-05). IndiaMART doesn't sign its pushes, so such a source runs in `token` mode.
# TODO(verify): IndiaMART treats a push as delivered on HTTP 200; whether it accepts our 202
# (or retries until the 48-hour cut-off) must be checked with a live Lead Manager account.
INDIAMART_FIELD_MAP: dict[LeadField, str] = {
    LeadField.CONTACT_NAME: "RESPONSE.SENDER_NAME",
    LeadField.COMPANY: "RESPONSE.SENDER_COMPANY",
    LeadField.EMAIL: "RESPONSE.SENDER_EMAIL",
    LeadField.PHONE: "RESPONSE.SENDER_MOBILE",
    LeadField.COUNTRY: "RESPONSE.SENDER_COUNTRY_ISO",
    LeadField.MESSAGE: "RESPONSE.QUERY_MESSAGE",
    LeadField.PRODUCT: "RESPONSE.QUERY_PRODUCT_NAME",
    LeadField.SOURCE_REF: "RESPONSE.UNIQUE_QUERY_ID",
}
PRESETS: dict[LeadFieldMapPreset, dict[LeadField, str]] = {
    LeadFieldMapPreset.GENERIC: GENERIC_FIELD_MAP,
    LeadFieldMapPreset.INDIAMART: INDIAMART_FIELD_MAP,
}
# A lead needs at least one of these to be worth an enquiry.
MEANINGFUL = (LeadField.EMAIL, LeadField.PHONE, LeadField.MESSAGE, LeadField.PRODUCT)


# ---------------------------------------------------------------- pure helpers


def preset_field_map(preset: LeadFieldMapPreset) -> dict[str, str]:
    return {f.value: key for f, key in PRESETS[preset].items()}


def sign(secret: str, body: bytes) -> str:
    """The `X-EximFlow-Signature` value for `body`."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def signature_valid(secret: str, body: bytes, header: str | None) -> bool:
    """Compared as bytes: Starlette decodes headers as latin-1, so a header may hold non-ASCII
    characters, which `compare_digest` refuses (TypeError) on `str` values."""
    if not header:
        return False
    return hmac.compare_digest(sign(secret, body).encode(), header.strip().lower().encode())


def _secret_aad(tenant_id: uuid.UUID) -> bytes:
    return value_aad(tenant_id, "lead_sources", "secret_encrypted")


def seal_secret(tenant_id: uuid.UUID, secret: str) -> bytes:
    """The signing secret as stored: AES-GCM under the field-encryption keys, bound to the
    workspace and column (ADR 0067)."""
    return get_field_cipher().encrypt(secret, aad=_secret_aad(tenant_id)).encode()


def open_secret(source: LeadSource) -> str | None:
    if source.secret_encrypted is None:
        return None
    try:
        return get_field_cipher().decrypt(
            bytes(source.secret_encrypted).decode(), aad=_secret_aad(source.tenant_id)
        )
    except (FieldDecryptionError, UnicodeDecodeError):
        log.warning("lead_secret_unreadable", lead_source_id=str(source.id))
        return None


def token_shape_ok(token: str) -> bool:
    return bool(_TOKEN.match(token))


def parse_body(body: bytes, content_type: str | None) -> dict[str, Any]:
    """A JSON object, or a form-encoded body (`a=1&b=2`). Anything else is a 400."""
    kind = (content_type or "").split(";", 1)[0].strip().lower()
    if "form-urlencoded" in kind:
        return _form(body)
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        if kind.endswith("json"):
            raise _bad_body() from None
        return _form(body)
    if not isinstance(data, dict):
        raise _bad_body()
    return data


def _form(body: bytes) -> dict[str, Any]:
    try:
        pairs = parse_qsl(body.decode(), keep_blank_values=False, strict_parsing=True)
    except (UnicodeDecodeError, ValueError):
        raise _bad_body() from None
    return dict(pairs)


def _bad_body() -> BadRequestError:
    return BadRequestError(copy.LEADS["body_invalid"], details={"code": "lead_body_invalid"})


def lookup(payload: Mapping[str, Any], key: str) -> Any:
    """The value at `key` (dotted for nested objects). A flat key containing dots wins."""
    if key in payload:
        return payload[key]
    value: Any = payload
    for part in key.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return None
        value = value[part]
    return value


def lead_text_key(value: str | None) -> str | None:
    """Case-folded, trimmed, inner whitespace collapsed: how product text is compared."""
    if value is None:
        return None
    text = _SPACES.sub(" ", value.strip()).lower()
    return text or None


def clean(field: LeadField, value: Any) -> str | None:
    """A lead value as stored: scalars only, trimmed, cut to the field's limit; emails lowered."""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    text = ("yes" if value else "no") if isinstance(value, bool) else str(value)
    text = _SPACES.sub(" ", text).strip() if field is not LeadField.MESSAGE else text.strip()
    if not text:
        return None
    text = text[: LEAD_LIMITS[field]]
    if field is LeadField.EMAIL:
        text = text.lower()
    return text


def map_lead(payload: Mapping[str, Any], field_map: Mapping[str, str]) -> dict[LeadField, str]:
    """Our lead fields from the sender's payload through the source's field map."""
    out: dict[LeadField, str] = {}
    for name, key in field_map.items():
        try:
            field = LeadField(name)
        except ValueError:
            continue
        value = clean(field, lookup(payload, key))
        if value is not None:
            out[field] = value
    return out


def email_ok(value: str) -> bool:
    return bool(_EMAIL.match(value))


def readable_lead(payload: Mapping[str, Any], field_map: Mapping[str, str]) -> dict[LeadField, str]:
    """The lead as stored: mapped, an invalid email dropped, and only then checked for something
    worth an enquiry (an email, phone, message or product), else a 400 `lead_empty`."""
    values = map_lead(payload, field_map)
    if LeadField.EMAIL in values and not email_ok(values[LeadField.EMAIL]):
        values.pop(LeadField.EMAIL)
    if not any(f in values for f in MEANINGFUL):
        raise BadRequestError(copy.LEADS["lead_empty"], details={"code": "lead_empty"})
    return values


def channel_for(kind: str | None) -> RequirementSource:
    """A marketplace source's enquiries are `marketplace`; website and other sources `website`.
    A CSV import without a source is `marketplace` (marketplaces that only export files)."""
    if kind is None or kind == LeadSourceKind.MARKETPLACE.value:
        return RequirementSource.MARKETPLACE
    return RequirementSource.WEBSITE


def find_match(
    keys: Iterable[LeadKey],
    *,
    source_id: uuid.UUID | None,
    values: Mapping[LeadField, str],
    now: datetime,
) -> tuple[LeadKey, str] | None:
    """The key this lead duplicates and why (`source_ref` or `email_product`): the in-memory
    twin of `LeadEnquiries.duplicate_of`, for imports. A reference matches the same reference
    from the same source; a row without a source matches other source-less rows (a marketplace
    export imported without naming its source)."""
    keys = list(keys)
    ref = values.get(LeadField.SOURCE_REF)
    if ref:
        for k in keys:
            if k.lead_source_id == source_id and k.source_ref == ref:
                return k, "source_ref"
    email = values.get(LeadField.EMAIL)
    product = lead_text_key(values.get(LeadField.PRODUCT))
    if email and product:
        since = now - timedelta(days=LEAD_DUPLICATE_WINDOW_DAYS)
        for k in keys:
            if (
                k.received_at >= since
                and (k.email or "").strip().lower() == email
                and lead_text_key(k.product) == product
            ):
                return k, "email_product"
    return None


# ---------------------------------------------------------------- writing enquiries


@dataclass(frozen=True, slots=True)
class SourceRef:
    id: uuid.UUID
    name: str
    kind: str
    # --- #653 enquiry owner: the lead lands with this member.
    default_owner_id: uuid.UUID | None = None


class LeadEnquiries:
    """Finds and writes enquiries made from leads, on one tenant session (intake and import)."""

    def __init__(
        self,
        ctx: TenantContext,
        sources: LeadSourceRepository,
        requirements: RequirementService,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._sources = sources
        self._requirements = requirements
        self._events = events

    @classmethod
    async def on(cls, ctx: TenantContext, db: DbSession) -> LeadEnquiries:
        return cls(
            ctx, LeadSourceRepository(db), await requirement_service(ctx, db), EventRepository(db)
        )

    async def sources(self) -> list[SourceRef]:
        return [
            SourceRef(s.id, s.name, s.kind, s.default_owner_id) for s in await self._sources.live()
        ]

    async def keys(self) -> list[LeadKey]:
        since = clock.now() - timedelta(days=LEAD_DUPLICATE_WINDOW_DAYS)
        return await self._sources.lead_keys(since=since)

    async def duplicate_of(
        self,
        source: SourceRef | None,
        values: Mapping[LeadField, str],
        *,
        received_at: datetime | None = None,
    ) -> Requirement | None:
        """The enquiry this lead repeats, locked; the lead's keys are locked first so two
        deliveries of one lead can't both create. The email + product window is measured from
        when the lead arrived (`received_at`, a lead parked during a hold, #730), else now."""
        ref = values.get(LeadField.SOURCE_REF)
        email = values.get(LeadField.EMAIL)
        product = lead_text_key(values.get(LeadField.PRODUCT))
        locks = []
        if source is not None and ref:
            locks.append(f"lead:{self._ctx.tenant_id}:ref:{source.id}:{ref}")
        if email:
            locks.append(f"lead:{self._ctx.tenant_id}:email:{email}")
        for key in sorted(locks):
            await self._sources.lock_lead(key)
        if source is not None and ref:
            found = await self._sources.enquiry_by_source_ref(source.id, ref)
            if found is not None:
                return found
        if email and product:
            since = (received_at or clock.now()) - timedelta(days=LEAD_DUPLICATE_WINDOW_DAYS)
            return await self._sources.enquiry_by_email_product(email, product, since=since)
        return None

    async def count_duplicate(
        self, enquiry: Requirement, source: SourceRef | None, *, via: str
    ) -> None:
        enquiry.lead_duplicates += 1
        await self._sources.flush()
        await self._events.append(
            self._ctx,
            type=LEAD_DUPLICATE_EVENT,
            subject_type="requirement",
            subject_id=enquiry.id,
            payload={
                "ref": enquiry.ref,
                "lead_source_id": str(source.id) if source else None,
                "lead_duplicates": enquiry.lead_duplicates,
                "via": via,
            },
        )

    async def create_from_import(
        self, source: SourceRef | None, values: Mapping[LeadField, str]
    ) -> uuid.UUID:
        return (await self.create(source, values, via="import")).id

    async def create(
        self,
        source: SourceRef | None,
        values: Mapping[LeadField, str],
        *,
        via: str,
        received_at: datetime | None = None,
    ) -> Requirement:
        """A new enquiry with no customer and the lead block (audit + `requirement.created` as
        any enquiry, through the requirement service)."""
        owner = source.default_owner_id if source else None
        if owner is not None and owner not in await MemberDirectory(self._sources.db).by_ids(
            [owner]
        ):
            owner = None  # the source's owner has left: the lead is still taken, unassigned
        detail = await self._requirements.create(
            RequirementCreate(
                source_channel=channel_for(source.kind if source else None),
                received_at=received_at or clock.now(),
                owner_user_id=owner,
            )
        )
        enquiry = await self._sources.enquiry(detail.id)
        assert enquiry is not None  # created just now in this transaction
        block = LeadBlock(
            **{f.value: v for f, v in values.items()},
            source_name=source.name if source else None,
            via="import" if via == "import" else "intake",
        )
        enquiry.lead_source_id = source.id if source else None
        enquiry.lead = block.model_dump(mode="json")
        await self._sources.flush()
        return enquiry


async def accept_lead(
    ctx: TenantContext,
    db: DbSession,
    source: LeadSource,
    values: Mapping[LeadField, str],
    *,
    received_at: datetime | None = None,
) -> LeadIntakeStatus:
    """A readable lead from a live, enabled `source` becomes an enquiry, or counts a duplicate on
    the enquiry it repeats. Runs in the caller's tenant transaction: live intake, and a lead parked
    while the workspace was on hold (#730, `received_at` = when it really arrived)."""
    enquiries = await LeadEnquiries.on(ctx, db)
    ref = SourceRef(source.id, source.name, source.kind, source.default_owner_id)
    existing = await enquiries.duplicate_of(ref, values, received_at=received_at)
    if existing is not None:
        await enquiries.count_duplicate(existing, ref, via="intake")
        log.info("lead_duplicate", lead_source_id=str(source.id))
        return LeadIntakeStatus.DUPLICATE
    enquiry = await enquiries.create(ref, values, via="intake", received_at=received_at)
    await EventRepository(db).append(
        ctx,
        type=LEAD_RECEIVED_EVENT,
        subject_type="requirement",
        subject_id=enquiry.id,
        payload={
            "ref": enquiry.ref,
            "requirement_id": str(enquiry.id),
            "lead_source_id": str(source.id),
            "lead_source_name": source.name,
            "default_owner_id": (str(source.default_owner_id) if source.default_owner_id else None),
            "who": (values.get(LeadField.COMPANY) or values.get(LeadField.CONTACT_NAME) or "")[
                :120
            ],
            "fields": sorted(f.value for f in values),
        },
    )
    log.info("lead_accepted", lead_source_id=str(source.id), requirement_id=str(enquiry.id))
    return LeadIntakeStatus.ACCEPTED


# ---------------------------------------------------------------- the public intake


class LeadIntakeService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def intake(
        self,
        token: str,
        body: bytes,
        *,
        content_type: str | None,
        signature: str | None,
    ) -> LeadIntakeStatus:
        tenant_id = await self._tenant_for(token)
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as db:
            sources = LeadSourceRepository(db)
            source = await sources.by_token(token, lock=True)
            if source is None or source.archived_at is not None or not source.enabled:
                raise _unknown_source()
            self._authenticate(source, body, signature)
            values = readable_lead(parse_body(body, content_type), source.field_map)
            source.last_lead_at = clock.now()
            # --- #730 platform holds (ADR 0761): accept and park; processed after release.
            if await workspace_hold(db, tenant_id) is not None:
                await park_lead(
                    db, ctx, lead_source_id=source.id, values=values, received_at=clock.now()
                )
                log.info("lead_parked", lead_source_id=str(source.id))
                return LeadIntakeStatus.ACCEPTED
            return await accept_lead(ctx, db, source, values)

    async def _tenant_for(self, token: str) -> uuid.UUID:
        if not token_shape_ok(token):
            raise _unknown_source()
        async with system_session(self._sessions) as db:
            tenant_id = await LeadSourceRepository(db).tenant_for_token(token)
        if tenant_id is None:
            raise _unknown_source()
        return tenant_id

    @staticmethod
    def _authenticate(source: LeadSource, body: bytes, signature: str | None) -> None:
        if source.auth_mode == LeadAuthMode.TOKEN.value:
            return
        secret = open_secret(source)
        if secret is None or not signature_valid(secret, body, signature):
            log.warning("lead_signature_invalid", lead_source_id=str(source.id))
            raise UnauthorizedError(
                copy.LEADS["signature_invalid"], details={"code": "lead_signature_invalid"}
            )


def _unknown_source() -> NotFoundError:
    return NotFoundError(copy.LEADS["source_not_found"], details={"code": "lead_source_not_found"})
