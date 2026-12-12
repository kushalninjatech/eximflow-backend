"""The alerts feed (HOM-04, HOM-01, ADR 0700): one list of what needs attention, per record.

Alerts are computed on read by the registered sources (never stored). What a person did to one
(snooze, assign) lives in `alert_states`, keyed by the alert's deterministic key. Other tickets
call `AlertFeedService.count()` (the owner dashboard, the Purser) and register more sources.

A source whose read permission the member lacks is skipped; snooze and assign need the source's
write permission (403). Entity scope is applied inside each source's queries (ADR 0130): a key
about another entity's record is a 404 like any key that is not produced for this member now.
"""

from __future__ import annotations

import builtins
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from app.core import clock, copy
from app.core.alert_constants import (
    ALERT_KEY_PATTERN,
    SNOOZE_MAX_DAYS,
    SNOOZE_MIN_MINUTES,
    AlertKind,
    alert_key,
)
from app.core.constants import AuditAction
from app.core.exceptions import (
    BadRequestError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.money_constants import ALERT_SEVERITY_ORDER, AlertSeverity
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.alert import AlertState
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.alerts import AlertStateRepository
from app.repositories.identity import TenantRepository
from app.repositories.records import MemberDirectory
from app.schemas.alerts import (
    AlertAction,
    AlertAmount,
    AlertAssignRequest,
    AlertCounts,
    AlertItem,
    AlertPage,
    AlertSnoozeRequest,
    AlertSubject,
)
from app.schemas.auth import CurrentUser
from app.services.alerts.registry import AlertContext, AlertSource, RawAlert, source_for, sources
from app.services.payments_support import tenant_today

_KEY = re.compile(ALERT_KEY_PATTERN)
_SEVERITY_RANK = {s: n for n, s in enumerate(ALERT_SEVERITY_ORDER)}
_AGGREGATE = "alert_state"


@dataclass(frozen=True)
class AlertFilters:
    kinds: tuple[AlertKind, ...] = ()
    severities: tuple[AlertSeverity, ...] = ()
    assignee: Literal["me", "none"] | uuid.UUID | None = None
    # Alerts due on or before this date (alerts without a date are left out).
    due_before: date | None = None
    include_snoozed: bool = False


@dataclass(frozen=True)
class _Live:
    """One alert as the sources produce it now, with what people did to it."""

    raw: RawAlert
    key: str
    source: AlertSource
    state: AlertState | None

    def snoozed(self, now: datetime) -> bool:
        return (
            self.state is not None
            and self.state.snoozed_until is not None
            and self.state.snoozed_until > now
        )

    @property
    def assignee(self) -> uuid.UUID | None:
        return self.state.assignee_user_id if self.state is not None else None


def parse_key(key: str) -> tuple[AlertKind, str, uuid.UUID]:
    """`kind:subject_type:subject_id`; `NotFoundError` for a key no source could produce."""
    try:
        if _KEY.match(key) is None:
            raise ValueError(key)
        kind, subject_type, subject_id = key.split(":")
        return AlertKind(kind), subject_type, uuid.UUID(subject_id)
    except ValueError:
        raise _not_found() from None


def _not_found() -> NotFoundError:
    return NotFoundError(copy.ALERT_FEED_ERRORS["not_found"], details={"code": "alert_not_found"})


def _amount_of(raw: RawAlert, visible: bool) -> AlertAmount | None:
    if raw.amount is None:
        return None
    currency, amount = raw.amount
    return AlertAmount(currency=currency, amount=amount if visible else None)


def _order(item: _Live) -> tuple[int, int, int, str]:
    due = item.raw.due_on
    return (
        _SEVERITY_RANK[item.raw.severity],
        1 if due is None else 0,
        0 if due is None else due.toordinal(),
        item.key,
    )


class AlertFeedService:
    def __init__(self, ctx: TenantContext, db: DbSession, current: CurrentUser) -> None:
        self._ctx = ctx
        self._db = db
        self._current = current
        self._states = AlertStateRepository(db)
        self._members = MemberDirectory(db)
        self._audit = AuditRepository(db)
        self._events = EventRepository(db)

    # ---------------------------------------------------------------- reads

    async def list(
        self, filters: AlertFilters, *, cursor: str | None, limit: int | None
    ) -> AlertPage:
        actx = await self._context()
        live = await self._live(actx)
        counts_of = _Counts(actx.now, self._current.user_id)
        chosen = [a for a in live if self._matches(a, filters)]
        counts = counts_of(chosen)
        shown = [a for a in chosen if filters.include_snoozed or not a.snoozed(actx.now)]
        shown.sort(key=_order)
        size = clamp_limit(limit)
        start = _offset(cursor)
        page = shown[start : start + size]
        more = start + size < len(shown)
        return AlertPage(
            items=await self._items(page, actx),
            next_cursor=encode_cursor((start + size,)) if more else None,
            counts=counts,
        )

    async def count(self) -> AlertCounts:
        actx = await self._context()
        return _Counts(actx.now, self._current.user_id)(await self._live(actx))

    # ---------------------------------------------------------------- writes

    async def snooze(self, key: str, data: AlertSnoozeRequest) -> AlertItem:
        actx = await self._context()
        live = await self._writable(key, actx)
        now = actx.now
        until = data.until if data.until is not None else now + timedelta(days=data.days or 0)
        if until <= now + timedelta(minutes=SNOOZE_MIN_MINUTES) or until > now + timedelta(
            days=SNOOZE_MAX_DAYS
        ):
            raise UnprocessableError(
                copy.ALERT_FEED_ERRORS["snooze_range"].format(days=SNOOZE_MAX_DAYS),
                details={"code": "snooze_range", "field": "until"},
            )
        row = await self._row(live)
        previous = row.snoozed_until
        row.snoozed_until = until
        await self._saved(row)
        await self._log(
            row,
            live,
            event="alert.snoozed",
            summary=copy.ALERT_FEED_AUDIT["snoozed"].format(key=live.key),
            changes={"snoozed_until": {"from": _iso(previous), "to": _iso(until)}},
            payload={"snoozed_until": until.isoformat()},
        )
        return (await self._items([_Live(live.raw, live.key, live.source, row)], actx))[0]

    async def unsnooze(self, key: str) -> AlertItem:
        actx = await self._context()
        live = await self._writable(key, actx)
        row = live.state
        if row is None or row.snoozed_until is None or row.snoozed_until <= actx.now:
            return (await self._items([live], actx))[0]  # nothing to undo
        row = await self._row(live)
        previous = row.snoozed_until
        row.snoozed_until = None
        await self._saved(row)
        await self._log(
            row,
            live,
            event="alert.unsnoozed",
            summary=copy.ALERT_FEED_AUDIT["unsnoozed"].format(key=live.key),
            changes={"snoozed_until": {"from": _iso(previous), "to": None}},
            payload={},
        )
        return (await self._items([_Live(live.raw, live.key, live.source, row)], actx))[0]

    async def assign(self, key: str, data: AlertAssignRequest) -> AlertItem:
        actx = await self._context()
        live = await self._writable(key, actx)
        target = data.assignee_user_id
        if target is not None and target not in await self._members.by_ids([target]):
            raise UnprocessableError(
                copy.ALERT_FEED_ERRORS["assignee_not_member"],
                details={"code": "assignee_not_member", "field": "assignee_user_id"},
            )
        if live.assignee == target:
            return (await self._items([live], actx))[0]  # already so; no event, no notification
        row = await self._row(live)
        previous = row.assignee_user_id
        row.assignee_user_id = target
        await self._saved(row)
        item = (await self._items([_Live(live.raw, live.key, live.source, row)], actx))[0]
        await self._log(
            row,
            live,
            event="alert.assigned",
            summary=copy.ALERT_FEED_AUDIT["assigned"].format(key=live.key),
            changes={
                "assignee_user_id": {
                    "from": str(previous) if previous else None,
                    "to": str(target) if target else None,
                }
            },
            payload={
                "assignee_user_id": str(target) if target else None,
                "previous_assignee_user_id": str(previous) if previous else None,
                "title": item.title,
                "href": live.raw.href,
            },
        )
        return item

    # ---------------------------------------------------------------- internals

    async def _context(self) -> AlertContext:
        tenant = await TenantRepository(self._db).get(self._ctx.tenant_id)
        return AlertContext(
            today=tenant_today(tenant),
            now=clock.now(),
            base_currency=tenant.base_currency if tenant is not None else "USD",
            amounts_visible=_amounts_visible(self._current),
            tenant=tenant,
            policy=self._current.policy,
            user_id=self._current.user_id,
        )

    async def _live(
        self, actx: AlertContext, only: AlertKind | None = None
    ) -> builtins.list[_Live]:
        """Every alert the member may read, with its state (one state query)."""
        raws: builtins.list[tuple[RawAlert, AlertSource]] = []
        for source in sources():
            if source.read_permission not in self._current.permissions:
                continue
            if only is not None and only not in source.kinds:
                continue
            raws.extend((raw, source) for raw in await source.collect(self._db, actx))
        keys = [alert_key(r.kind, r.subject_type, r.subject_id) for r, _ in raws]
        states = await self._states.by_keys(keys)
        return [
            _Live(raw, key, source, states.get(key))
            for (raw, source), key in zip(raws, keys, strict=True)
            if only is None or raw.kind is only
        ]

    async def _writable(self, key: str, actx: AlertContext) -> _Live:
        """The live alert for `key` when this member may change it: no source for the kind is a
        404; a source the member may not read is a 403; an alert the source does not produce for
        this member now (another workspace's or entity's, or one that stopped) is a 404; a source
        the member may read but not write is a 403."""
        kind, _subject_type, _subject_id = parse_key(key)
        source = source_for(kind)
        if source is None:
            raise _not_found()
        perms = self._current.permissions
        if source.read_permission not in perms:
            raise self._forbidden(source)
        for live in await self._live(actx, only=kind):
            if live.key == key:
                if source.write_permission not in perms:
                    raise self._forbidden(source)
                return live
        raise _not_found()

    @staticmethod
    def _forbidden(source: AlertSource) -> PermissionDeniedError:
        return PermissionDeniedError(
            copy.ALERT_FEED_ERRORS["forbidden"],
            context={"permission": source.write_permission.value},
        )

    async def _row(self, live: _Live) -> AlertState:
        return await self._states.get_or_create_locked(
            self._ctx.tenant_id,
            key=live.key,
            kind=live.raw.kind.value,
            subject_type=live.raw.subject_type,
            subject_id=live.raw.subject_id,
        )

    async def _saved(self, row: AlertState) -> None:
        # Last writer wins (an alert is a computed record: no If-Match).
        row.version += 1
        row.updated_by = self._ctx.actor_id
        if row.created_by is None:
            row.created_by = self._ctx.actor_id
        await self._db.flush()

    async def _log(
        self,
        row: AlertState,
        live: _Live,
        *,
        event: str,
        summary: str,
        changes: dict[str, dict[str, str | None]],
        payload: dict[str, str | None],
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=_AGGREGATE,
            subject_id=row.id,
            summary=summary,
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=live.raw.subject_type,
            subject_id=live.raw.subject_id,
            payload={
                "key": live.key,
                "kind": live.raw.kind.value,
                **payload,
                "permission": live.source.read_permission.value,
            },
        )

    def _matches(self, live: _Live, f: AlertFilters) -> bool:
        raw = live.raw
        if f.kinds and raw.kind not in f.kinds:
            return False
        if f.severities and raw.severity not in f.severities:
            return False
        if f.due_before is not None and (raw.due_on is None or raw.due_on > f.due_before):
            return False
        if f.assignee == "me":
            return live.assignee == self._current.user_id
        if f.assignee == "none":
            return live.assignee is None
        if isinstance(f.assignee, uuid.UUID):
            return live.assignee == f.assignee
        return True

    async def _items(self, lives: Sequence[_Live], actx: AlertContext) -> builtins.list[AlertItem]:
        ids = list(dict.fromkeys(a.assignee for a in lives if a.assignee is not None))
        names = {u: m.full_name for u, m in (await self._members.by_ids(ids)).items()}
        perms = self._current.permissions
        out: builtins.list[AlertItem] = []
        for live in lives:
            raw = live.raw
            template = copy.ALERT_FEED[raw.kind.value]
            actions = [
                AlertAction(code="open", label=copy.ALERT_ACTION_LABELS["open"], href=raw.href)
            ]
            if live.source.write_permission in perms:
                actions += [
                    AlertAction(code="snooze", label=copy.ALERT_ACTION_LABELS["snooze"]),
                    AlertAction(code="assign", label=copy.ALERT_ACTION_LABELS["assign"]),
                ]
            out.append(
                AlertItem(
                    key=live.key,
                    kind=raw.kind,
                    kind_label=copy.ALERT_KIND_LABELS[raw.kind.value],
                    severity=raw.severity,
                    severity_label=copy.ALERT_SEVERITY_LABELS[raw.severity.value],
                    title=template["title"].format_map(raw.params),
                    message=template["message"].format_map(raw.params) or None,
                    due_on=raw.due_on,
                    days_left=(raw.due_on - actx.today).days if raw.due_on is not None else None,
                    subject=AlertSubject(
                        type=raw.subject_type,
                        id=raw.subject_id,
                        ref=raw.subject_ref,
                        href=raw.href,
                    ),
                    amount=_amount_of(raw, actx.amounts_visible),
                    assignee_user_id=live.assignee,
                    assignee_name=names.get(live.assignee) if live.assignee else None,
                    snoozed_until=live.state.snoozed_until if live.state is not None else None,
                    actions=actions,
                )
            )
        return out


class _Counts:
    """Counts over a set of alerts: snoozed ones are counted apart, not in the totals."""

    def __init__(self, now: datetime, user_id: uuid.UUID) -> None:
        self._now = now
        self._user = user_id

    def __call__(self, lives: Sequence[_Live]) -> AlertCounts:
        open_ = [a for a in lives if not a.snoozed(self._now)]
        return AlertCounts(
            total=len(open_),
            critical=sum(1 for a in open_ if a.raw.severity is AlertSeverity.CRITICAL),
            warning=sum(1 for a in open_ if a.raw.severity is AlertSeverity.WARNING),
            info=sum(1 for a in open_ if a.raw.severity is AlertSeverity.INFO),
            assigned_to_me=sum(1 for a in open_ if a.assignee == self._user),
            snoozed=len(lives) - len(open_),
        )


def _offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    (value,) = decode_cursor(cursor, arity=1)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise BadRequestError("This page link is no longer valid. Reload the list.")
    return value


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _amounts_visible(current: CurrentUser) -> bool:
    """Receivable amounts need finance access (ADR 0044), as on the dashboard."""
    return Permission.FINANCE_READ in current.permissions
