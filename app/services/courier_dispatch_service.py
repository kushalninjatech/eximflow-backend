"""Courier dispatches of original documents (ADR 0357, DOC-11): which courier, the AWB, what was
inside, to whom, and when it was sent and delivered. Nothing is sent or tracked from here.

- A dispatch belongs to one shipment and optionally to one of its document sets (422
  `dispatch_set_foreign`). Contents rows name a document of the shipment (422
  `dispatch_document_foreign`) or are free text.
- Courier `other` needs a name (422 `courier_name_required`); the tracking link is built from a
  static per-courier template (`app.core.courier_constants`), never fetched.
- Status `prepared -> sent -> delivered | returned`. `sent` stamps `sent_at`, `delivered` and
  `returned` stamp `delivered_at` (now unless given). A status that goes back, or skips `sent`,
  is 409 `dispatch_transition_invalid`; dates that don't fit the status are 422
  `dispatch_dates_invalid`.
- Answers in this order (ADR 0074): 404, archived (409 `dispatch_archived`), the status (409), then
  the version (412).
- Entity scope follows the shipment (ADR 0130): the repository joins it on every read.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.courier_constants import TRANSITIONS, Courier, DispatchStatus, tracking_url
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.models.courier_dispatch import CourierDispatch
from app.models.document import Document
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.courier_dispatch import CourierDispatchRepository
from app.schemas.courier_dispatch import (
    CourierDispatchCreate,
    CourierDispatchRead,
    CourierDispatchUpdate,
    DispatchContent,
    DispatchContentRead,
)
from app.schemas.pagination import Page

SUBJECT = "courier_dispatch"
T = copy.COURIER_DISPATCHES
_STATUS_EVENTS = {
    DispatchStatus.SENT: "courier_dispatch.sent",
    DispatchStatus.DELIVERED: "courier_dispatch.delivered",
    DispatchStatus.RETURNED: "courier_dispatch.returned",
}
_ENDED = (DispatchStatus.DELIVERED.value, DispatchStatus.RETURNED.value)


@dataclass(frozen=True)
class CourierDispatchRepositories:
    dispatches: CourierDispatchRepository
    audit: AuditRepository
    events: EventRepository


def _unprocessable(code: str, message: str, **details: Any) -> UnprocessableError:
    return UnprocessableError(message, details={"code": code, **details})


def _conflict(code: str, message: str, **details: Any) -> ConflictError:
    return ConflictError(message, details={"code": code, **details})


def foreign_documents(
    contents: Sequence[DispatchContent],
    documents: dict[uuid.UUID, Document],
    shipment_id: uuid.UUID,
) -> builtins.list[uuid.UUID]:
    """Contents documents that aren't live documents of the shipment, in the order given."""
    out: builtins.list[uuid.UUID] = []
    for row in contents:
        if row.document_id is None:
            continue
        doc = documents.get(row.document_id)
        if doc is None or doc.archived_at is not None or doc.shipment_id != shipment_id:
            out.append(row.document_id)
    return out


def check_transition(current: str, target: DispatchStatus) -> None:
    """Forward only, one step at a time (409 `dispatch_transition_invalid`)."""
    if target.value == current:
        return
    if target not in TRANSITIONS[DispatchStatus(current)]:
        raise _conflict(
            "dispatch_transition_invalid",
            T["transition_invalid"].format(current=current, target=target.value),
            current=current,
            target=target.value,
        )


class CourierDispatchService:
    def __init__(self, ctx: TenantContext, repos: CourierDispatchRepositories) -> None:
        self._ctx = ctx
        self._r = repos

    # ================================================================ writes

    async def create(self, data: CourierDispatchCreate) -> CourierDispatchRead:
        shipment = await self._r.dispatches.live_shipment(data.shipment_id)
        if shipment is None:
            raise _unprocessable("shipment_not_found", T["shipment_not_found"], field="shipment_id")
        courier_name = self._courier_name(data.courier, data.courier_name)
        await self._check_set(data.document_set_id, shipment.id)
        await self._check_documents(data.contents, shipment.id)
        recipient_name = await self._recipient_name(data.recipient_party_id, data.recipient_name)
        if recipient_name is None:
            raise _unprocessable(
                "recipient_name_required", T["recipient_name_required"], field="recipient_name"
            )
        row = CourierDispatch(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            shipment_id=shipment.id,
            document_set_id=data.document_set_id,
            courier=data.courier.value,
            courier_name=courier_name,
            awb=data.awb,
            recipient_party_id=data.recipient_party_id,
            recipient_name=recipient_name,
            recipient_country=data.recipient_country,
            contents=_contents_json(data.contents),
            status=DispatchStatus.PREPARED.value,
            note=data.note,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        row = await self._r.dispatches.add(row)
        read = await self._fresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["created"].format(
                awb=row.awb, courier=copy.COURIER_NAMES.get(row.courier, row.courier)
            )[:500],
            changes=changes_between({}, _snapshot(row)),
        )
        await self._event(row, "courier_dispatch.created", contents=len(row.contents))
        return read

    async def update(
        self, dispatch_id: uuid.UUID, data: CourierDispatchUpdate, *, expected_version: int
    ) -> CourierDispatchRead:
        row = await self._writable(dispatch_id)
        # The status answers before the version (a repeated move with an old ETag gets the 409).
        if data.status is not None:
            check_transition(row.status, data.status)
        ensure_version(expected_version, row.version)
        before = _snapshot(row)
        sent = data.model_fields_set
        if "document_set_id" in sent:
            await self._check_set(data.document_set_id, row.shipment_id)
            row.document_set_id = data.document_set_id
        if data.contents is not None:
            await self._check_documents(data.contents, row.shipment_id)
            row.contents = _contents_json(data.contents)
        courier = data.courier or Courier(row.courier)
        row.courier_name = self._courier_name(
            courier, data.courier_name if "courier_name" in sent else row.courier_name
        )
        row.courier = courier.value
        if data.awb is not None:
            row.awb = data.awb
        if "recipient_party_id" in sent:
            row.recipient_party_id = data.recipient_party_id
            if data.recipient_party_id is not None and data.recipient_name is None:
                row.recipient_name = await self._recipient_name(data.recipient_party_id, None) or ""
        if data.recipient_name is not None:
            await self._recipient_name(row.recipient_party_id, data.recipient_name)
            row.recipient_name = data.recipient_name
        if data.recipient_country is not None:
            row.recipient_country = data.recipient_country
        if "note" in sent:
            row.note = data.note
        moved = self._apply_status(row, data)
        changes = changes_between(before, _snapshot(row))
        if not changes:
            return await self._fresh(row)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        read = await self._fresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["updated"].format(awb=row.awb)[:500],
            changes=changes,
        )
        await self._event(
            row,
            _STATUS_EVENTS[moved] if moved else "courier_dispatch.updated",
            fields=sorted(changes),
        )
        return read

    async def archive(self, dispatch_id: uuid.UUID, *, expected_version: int) -> None:
        row = await self._writable(dispatch_id)
        ensure_version(expected_version, row.version)
        now = clock.now()
        row.archived_at = now
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.dispatches.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=T["archived_audit"].format(awb=row.awb)[:500],
            changes={"archived_at": {"from": None, "to": now.isoformat()}},
        )
        await self._event(row, "courier_dispatch.archived")

    # ================================================================ reads

    async def get(self, dispatch_id: uuid.UUID) -> CourierDispatchRead:
        row = await self._r.dispatches.get_one(dispatch_id)
        if row is None:
            raise NotFoundError(T["not_found"])
        return (await self._reads([row]))[0]

    async def list(
        self, *, shipment_id: uuid.UUID | None, cursor: str | None, limit: int | None
    ) -> Page[CourierDispatchRead]:
        rows, next_cursor = await self._r.dispatches.search(
            shipment_id=shipment_id, cursor=cursor, limit=limit
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    # ================================================================ helpers

    async def _writable(self, dispatch_id: uuid.UUID) -> CourierDispatch:
        row = await self._r.dispatches.get_one(dispatch_id, lock=True)
        if row is None:
            raise NotFoundError(T["not_found"])
        if row.archived_at is not None:
            raise _conflict("dispatch_archived", T["archived"])
        return row

    @staticmethod
    def _courier_name(courier: Courier, name: str | None) -> str | None:
        """The courier's own name, only for `other` (a named courier needs none)."""
        if courier is not Courier.OTHER:
            return None
        if not name:
            raise _unprocessable(
                "courier_name_required", T["courier_name_required"], field="courier_name"
            )
        return name

    async def _check_set(self, set_id: uuid.UUID | None, shipment_id: uuid.UUID) -> None:
        if set_id is None:
            return
        found = await self._r.dispatches.document_set(set_id)
        if found is None or found.archived_at is not None or found.shipment_id != shipment_id:
            raise _unprocessable("dispatch_set_foreign", T["set_foreign"], field="document_set_id")

    async def _check_documents(
        self, contents: Sequence[DispatchContent], shipment_id: uuid.UUID
    ) -> None:
        ids = [c.document_id for c in contents if c.document_id is not None]
        foreign = foreign_documents(contents, await self._r.dispatches.documents(ids), shipment_id)
        if foreign:
            raise _unprocessable(
                "dispatch_document_foreign",
                T["document_foreign"].format(count=len(foreign)),
                document_ids=[str(d) for d in foreign],
            )

    async def _recipient_name(self, party_id: uuid.UUID | None, name: str | None) -> str | None:
        """The name to keep: the one given, else the party's. The party must be a live one."""
        party = None
        if party_id is not None:
            party = await self._r.dispatches.live_party(party_id)
            if party is None:
                raise _unprocessable(
                    "recipient_not_found", T["recipient_not_found"], field="recipient_party_id"
                )
        if name:
            return name
        return (party.display_name or party.legal_name)[:200] if party else None

    @staticmethod
    def _apply_status(row: CourierDispatch, data: CourierDispatchUpdate) -> DispatchStatus | None:
        """Move the status and stamp the dates; the status that was moved to, or None."""
        moved = data.status if data.status and data.status.value != row.status else None
        status = moved.value if moved else row.status
        sent_at, delivered_at = row.sent_at, row.delivered_at
        if moved is DispatchStatus.SENT:
            sent_at = data.sent_at or clock.now()
        elif moved is not None:
            delivered_at = data.delivered_at or clock.now()
        # Dates the move didn't use: only for a status that has them.
        if data.sent_at is not None and moved is not DispatchStatus.SENT:
            if status == DispatchStatus.PREPARED.value:
                raise _unprocessable(
                    "dispatch_dates_invalid", T["sent_at_not_allowed"], field="sent_at"
                )
            sent_at = data.sent_at
        if data.delivered_at is not None and moved not in (
            DispatchStatus.DELIVERED,
            DispatchStatus.RETURNED,
        ):
            if status not in _ENDED:
                raise _unprocessable(
                    "dispatch_dates_invalid", T["delivered_at_not_allowed"], field="delivered_at"
                )
            delivered_at = data.delivered_at
        if sent_at and delivered_at and delivered_at < sent_at:
            raise _unprocessable(
                "dispatch_dates_invalid", T["delivered_before_sent"], field="delivered_at"
            )
        row.status, row.sent_at, row.delivered_at = status, sent_at, delivered_at
        return moved

    async def _fresh(self, row: CourierDispatch) -> CourierDispatchRead:
        await self._r.dispatches.flush()
        await self._r.dispatches.refresh(row)
        return (await self._reads([row]))[0]

    async def _reads(self, rows: Sequence[CourierDispatch]) -> builtins.list[CourierDispatchRead]:
        if not rows:
            return []
        refs = await self._r.dispatches.shipment_refs(list({r.shipment_id for r in rows}))
        return [_read(r, refs.get(r.shipment_id, "")) for r in rows]

    async def _event(self, row: CourierDispatch, type_: str, **extra: Any) -> None:
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "awb": row.awb,
                "courier": row.courier,
                "shipment_id": str(row.shipment_id),
                "status": row.status,
                **extra,
            },
        )


def _contents_json(contents: Sequence[DispatchContent]) -> builtins.list[dict[str, Any]]:
    return [c.model_dump(mode="json") for c in contents]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _snapshot(row: CourierDispatch) -> dict[str, Any]:
    return {
        "document_set_id": str(row.document_set_id) if row.document_set_id else None,
        "courier": row.courier,
        "courier_name": row.courier_name,
        "awb": row.awb,
        "recipient_party_id": str(row.recipient_party_id) if row.recipient_party_id else None,
        "recipient_name": row.recipient_name,
        "recipient_country": row.recipient_country,
        "contents": [
            f"{c.get('document_id')}:{c['label']}:{c['originals']}+{c['copies']}"
            for c in row.contents
        ],
        "status": row.status,
        "sent_at": _iso(row.sent_at),
        "delivered_at": _iso(row.delivered_at),
        "note": row.note,
    }


def _read(row: CourierDispatch, shipment_ref: str) -> CourierDispatchRead:
    return CourierDispatchRead(
        id=row.id,
        shipment_id=row.shipment_id,
        shipment_ref=shipment_ref,
        document_set_id=row.document_set_id,
        courier=Courier(row.courier),
        courier_name=row.courier_name,
        awb=row.awb,
        recipient_party_id=row.recipient_party_id,
        recipient_name=row.recipient_name,
        recipient_country=row.recipient_country,
        contents=[DispatchContentRead(**c) for c in row.contents],
        status=DispatchStatus(row.status),
        sent_at=row.sent_at,
        delivered_at=row.delivered_at,
        tracking_url=tracking_url(row.courier, row.awb),
        note=row.note,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
    )
