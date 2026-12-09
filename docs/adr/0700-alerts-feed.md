# 0700 · Alerts feed

- Status: accepted
- Date: 2026-12-10
- Screens: HOM-04, HOM-01 · Ticket: #651 (V1 parity, Expodite) · Migration 0700
- Extends: ADR 0123 (owner dashboard: its `alerts` field stays, counts per code)

## Context

The owner dashboard lists alerts as counts per code ("3 exports past their proceeds deadline").
People need the records themselves: which export, how late, how much, whose job it is, and a way to
say "not now". Expodite, the Indian export ERP first customers compare us with, has one list of
everything that needs attention. This ADR is the contract; later tickets add kinds without a
migration.

## Decision

1. **Alerts are computed on read, never stored.** Each kind is produced by a registered source
   from existing records. Only what a person did to an alert (snooze, assign) is stored, in
   `alert_states` keyed by the alert's deterministic key. An alert no longer produced disappears;
   its state row stays (harmless, no cleanup job).
2. **Key** = `"{kind}:{subject_type}:{subject_id}"` (`proceeds_deadline_near:invoice:3f0c...`), the
   same on every read, so state attaches to it. A path key must match `ALERT_KEY_PATTERN`.
3. **Every kind is declared now** (`AlertKind`, and the CHECK on `alert_states.kind`), including
   kinds whose sources land in #668, #669 and #661. A kind with no source produces nothing.
4. **Proceeds logic moved** to `app/services/proceeds_deadlines.py::proceeds_at_risk`, unchanged;
   the dashboard and the feed both call it. The dashboard's output is byte for byte the same.
5. **Permissions per source.** `GET /alerts` and `/alerts/count` need `trade:read`. A source has a
   `read_permission` and a `write_permission`; a source the member may not read is skipped. Snooze
   and assign: no source for the kind is 404; a source the member may not read is 403; an alert the
   source does not produce for this member now (another workspace, another entity, one that
   stopped) is 404; a source the member may read but not write is 403. Finance records use
   `finance:read`/`finance:write`; the others their `SubjectSpec`.
6. **Entity scope (ADR 0130).** Every source query on an entity-scoped model applies the member's
   scope explicitly (the `DashboardRepository._in_scope` pattern). A member limited to entity A
   never sees an alert about entity B's record; its key is 404.
7. **Snooze**: `until` must be later than now + 59 minutes and at most now + 90 days, else 422
   `snooze_range`; `days` is 1-90. A snoozed alert is left out of the list and the counts (counted
   in `counts.snoozed`) until `snoozed_until` passes; `include_snoozed=true` shows it. No timer:
   the read compares with `clock.now()`. Unsnoozing an alert that is not snoozed is a no-op (200).
8. **Assign**: the assignee must be an active member (`MemberDirectory.by_ids`), else 422
   `assignee_not_member`; `null` clears. Assigning someone already assigned is a no-op. Each change
   emits `alert.assigned`; the in-app notification `alert_assigned` (email off by default) goes to
   the assignee only when they hold the source's read permission (`Draft.requires`) and are not the
   actor.
9. **Writes are last-writer-wins** (an alert is a computed record: no `If-Match`, no `ETag`). Every
   write: audit (`subject_type = alert_state`) and an event on the alert's record (`alert.snoozed`,
   `alert.unsnoozed`, `alert.assigned`), so the record's history shows it.
10. **Sorting**: severity (critical, warning, info), then `due_on` ascending (no date last), then
    key. Pagination: an opaque offset cursor over that order. Each source returns at most
    `MAX_PER_SOURCE` = 200 items, most urgent first, in a fixed number of queries (no per-row
    queries). A key beyond a source's 200 most urgent is not found. `due_before` is inclusive and
    never matches an alert without a date.
11. **Dates are the tenant's** (`tenant_today`); `days_left = (due_on - today).days`, negative when
    passed.
12. **Amounts**: an item carries `amount {currency, amount}` for money kinds; `amount.amount` is
    `null` when the member can't see money (`finance:read`, as the dashboard). Never summed here.
    The proceeds source needs `finance:read` itself, so today the null only shows for a future
    source with a lower read permission; the feed applies it either way.

## The four kinds built here

| kind | records | rule | severity | read / write |
|---|---|---|---|---|
| `proceeds_deadline_passed` | `proceeds_at_risk` items | `days_left < 0` | critical | `finance:read` / `finance:write` |
| `proceeds_deadline_near` | same | `0 <= days_left <= 30` | warning | same |
| `lot_expiring_unallocated` | lots, not reversed, free stock | `expires_on <= today + expiry_alert_days` (the workspace's purchasing setting; default 30; the row is never created) | critical when expired, else warning | `trade:read` / `trade:write` |
| `registration_expiring` | live company registrations | `valid_to <= today + 60` | critical when expired, warning within 30 days, else info | `tenant:read` / `settings:manage` |

## How a later ticket adds a kind

1. Add copy: `copy.ALERT_FEED[kind]` (`title`, `message`; the kind's label is already there).
2. Write `app/services/alerts/sources/<name>.py`: a class with `kinds`, `read_permission`,
   `write_permission` and `async collect(db, actx) -> list[RawAlert]` (queries in a repository,
   entity scope applied explicitly, at most `MAX_PER_SOURCE` rows, a fixed number of queries), and
   `register(...)` it at import.
3. Append one import line to `sources/__init__.py`. No migration, no route, no other file.

## Consequences

- One list replaces five screens; the owner dashboard (#652) reads `AlertFeedService.count()`.
- Snooze and assign survive an alert disappearing and reappearing (same key, same state).
- A source that is slow slows the whole read; each is bounded to 200 rows and a few queries.
