# 0235 · Screening results, holds on orders and documents, decisions, re-screening

- Status: accepted
- Date: 2026-12-02
- Implements: GLOBAL_PLAN §5.5 (screening, holds), Build Map row 115 (screening log); screens
  PTY-10, SCR-01
- Extends: ADR 0076 (event hooks), 0022 (timers), 0074 (archived records), 0088 (sales orders),
  0095 (finalise), 0053 (finalize approvals), 0102 (invoice lifecycle)

## Decision

### 1. Records

- `screenings` (tenant, RLS): one run of one party — its names and country as screened, every
  list and version used (`lists`, and `versions_key`, a hash of the version ids), the trigger and
  the record that caused it (`context_type`/`context_id`), status (`clear`/`potential_match`),
  counts, who asked. The newest screening of a party is its *latest* (partial unique index).
- `screening_matches` (tenant, RLS, versioned for `If-Match`): one listed entry hit, with a copy
  of what matched (list, version label, entry id and fingerprint, listed and matched names, type,
  programmes, countries, listing date, score, match type), its status (`pending`, `cleared`,
  `confirmed`, `authorised`, `superseded`) and the decision (who, when, reason, authorisation
  reference). Screenings count their `pending` and `confirmed` matches.
- Every result names its list and version; the publisher's file stays authoritative (shown with
  the lists).

### 2. Triggers

- Party created, renamed (legal or display name), moved to another country, or restored: an
  in-transaction event hook on `party.created|updated|restored` (ADR 0076), so imports and every
  other path that creates parties through the party service are covered. A failing screening is
  logged and undone (hook savepoint) without failing the party write.
- A list update: section 5.
- By hand: `POST /parties/{id}/screenings` (`master:write`; 409 `no_lists` without lists,
  `subject_archived` for an archived party). The manual twin of every trigger.
- The holds (section 3) screen a party first when it has no screening against the current
  versions, or its names changed since.

With no list loaded the module is inert: nothing is screened, nothing is held.

### 3. Holds

While any party of the record has a match that holds — `pending` (undecided) or `confirmed`
without an authorisation (ADR 0234 §5) — these answer **409 problem+json with
`details.code = "screening_unresolved"`**:

- confirming a sales order (`POST …/transitions {to: confirmed}`; parties: the customer and the
  lines' suppliers);
- finalising a document, by hand (`POST /documents/{id}/finalize`) or through Approvals (the
  `finalize_document` guard and its outbox action); parties: the shipment's (customer, shipper,
  consignee, notify party, forwarder, broker), else the sales or purchase order's, and the issuer;
- finalising an invoice (`POST /invoices/{id}/finalize`); parties: the customer and those of its
  shipment and sales order.

`details.parties = [{party_id, name, screening_id, pending_matches, confirmed_matches, match_ids,
pending_match_ids, confirmed_match_ids}]`, so a client can open the decision at once; the detail
text says which parties are undecided and which are confirmed.

Permission, existence, state and version checks answer first; the hold is the last check before
the change. A party with no screening against the current versions (or renamed since) is
screened by the hold **in a short transaction of its own** with the same tenant context
(`ScreeningService._screen_apart`, sessions on the same engine), committed before the hold
answers: a 409 rolls back the request but keeps that screening and its matches, which the
problem names. Holds never cancel, reject or report anything.

### 4. Decisions

`POST /screening-matches/{id}/decide {decision, reason, authorisation_reference?}` with
`If-Match`: `cleared` and `confirmed` need `screening:decide` (owners and finance; not admins, as
with payees), `authorised` needs `screening:authorise` (owners) and a reference (ADR 0234 §5).
Order of answers: 404, 403, 409 `match_superseded` (only matches of the party's latest screening
can be decided), 412/428, 422. A reason of at least 10 characters is required. The decision is
audited on the party (status, reason and reference as field changes) with a
`screening_match.decided` event.

A later screening carries a decision over when the party's names and country are the same
(`name_key`) and the listed entry is the same (list, entry id, fingerprint of its names, type,
countries and birth dates); the copy points at the original (`carried_from_id`). Anything else
comes back as `pending`.

### 5. Re-screening after a list update

When a list gets a new current version, every active workspace gets a `screening.rescreen` timer
(due now, deduplicated per version). Its handler screens up to `SCREENING_RESCREEN_BATCH` live
(not archived) parties whose latest screening wasn't against the current versions, and schedules
the next batch when the batch was full. Idempotent: screened parties are no longer stale. Each
screening records the list and version it used.

### 6. API (ADR 0081)

`GET /screening-lists`, `GET /screenings` (`party_id`, `status`, `unresolved`, `latest_only`,
cursor), `GET /screenings/{id}` (with matches), `GET/POST /parties/{id}/screenings`,
`POST /screening-matches/{id}/decide`. Reads need `master:read`. `GET /screenings?unresolved=true`
lists parties whose latest screening holds (undecided or confirmed matches).

## Consequences

- A party with a pending match holds every order and document it is on, in every module that
  calls the hold; new modules that commit a trade (G2 export controls, declarations) call
  `ScreeningService.ensure_clear` too.
- Contacts and directors are not screened yet; nor is an AI explanation offered (later, behind a
  switch, never deciding).
- No notification on a new hit yet (the notifications rules table belongs to the notifications
  work); SCR-01 lists them with `unresolved=true`.
