# 0028 · Live event stream (SSE) with after-commit publishing and resume

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §3.3 (events), §5 (`/v1/stream`)

## Decision

1. **Publish after commit.** `EventRepository.append` registers an after-commit callback on the session
   (`app/db/after_commit.py`); `tenant_session` runs callbacks only after a successful commit and drops
   them on rollback. Every domain event of every module is therefore streamed, and never one that was
   rolled back. Publishing is best effort: a failure is logged, never turns a committed write into an
   error; clients recover through resume.
2. **Fan-out** through a `StreamBus` port: Redis pub/sub, one channel per tenant
   (`stream:<cell>:<tenant_id>`); in-memory fake for tests and single-process dev.
3. **`GET /api/v1/stream`** (any member, `tenant:read`): subscribe first, then replay from
   `domain_events` when `Last-Event-ID` (header, or `last_event_id` query for clients that can't set
   headers) is given, then forward live messages, skipping ids already replayed. Frames:
   `id: <event uuid>`, `event: <domain event type>`, `data: <json>`; `: heartbeat` every 15 s; a
   `retry: 3000` hint; connections end after 5 minutes and clients reconnect with `Last-Event-ID`.
   Events may name `audience_user_ids` in their payload to reach only some users.
4. **Resume window.** Event ids are UUIDv7; the replay starts at the last id's timestamp minus 5 s so
   events committed slightly out of id order are not missed. Clients dedupe by id. More than 500 missed
   events → `event: stream.reset` and the client reloads.
5. The stream holds no database transaction: the request's `DB` dependency is not used; the replay opens
   one short tenant transaction.

## Consequences

- Each open stream holds one Redis pub/sub connection per API process.
- A transaction open longer than the skew could still be missed by a resume; the reset/reload path
  and periodic list refreshes cover it.
