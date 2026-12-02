# 0116 · Tally sync: events → timers → sync items; leases, results, retries

- Status: accepted
- Date: 2026-12-02
- Implements: CLAUDE.md hard rule 4 for the Tally bridge, CORE_PRODUCT_CHECKLIST §4.17, TLY-01
- Builds on: ADR 0022 (timers), 0027 (backoff, attempts), 0076 (in-transaction event hooks),
  0102 (notes, cancellation, allocation undo)

## Context

Tally is reached only by the bridge on the customer's PC, which pulls; we can't push. Vouchers
must follow the records exactly once, survive crashes on either side, and never be posted twice
into a company's books.

## Decision

1. **No request handler queues Tally work.** An in-transaction event hook (`tally.sync`) watches
   `party.created/updated`, `invoice.issued/cancelled`, `invoice_note.issued/updated/cancelled`,
   `payment.allocated/auto_allocated/allocation_reversed`. Only while the workspace's sync is on
   it schedules a `tally.reconcile` timer due now (dedupe key per event). The worker's timer
   dispatcher runs the reconcile, which makes the record's **sync items** match it: one ledger
   per customer version (unsent older versions superseded), one sales voucher per issued
   commercial invoice, one voucher per issued note, one receipt per live allocation. Cancelled or
   undone records: an unsent item is cancelled; one in (or on its way to) Tally gets a
   `cancel_voucher` item after it. Everything has an idempotency key; reconciling twice changes
   nothing. Records dated before `sync_from` are not sent.
2. **`tally_sync_items` is the bridge's pull outbox and the sync log**: kind, source record,
   revision, idempotency key, status (pending, leased, succeeded, failed, needs_attention,
   cancelled, superseded), attempts, next attempt, generation, dependency, the payload last sent,
   Tally's id/number/type/date, a readable error and Tally's own words.
3. **Leases.** `GET /bridge/tally/jobs` claims due pending items `FOR UPDATE SKIP LOCKED` in
   dependency order (masters and ledgers, sales vouchers, debit notes, credit notes, receipts,
   cancellations) and **builds payloads then**, from the current records and mapping (ADR 0117),
   so a retry after a fix sends the fixed voucher. An item waits for another (`depends_on`: the
   customer's ledger, the invoice's sales voucher) unless that one is earlier in the same job; a
   missing mapping or rate parks it as `needs_attention` with a message that says what to add;
   saving the mapping re-queues those. Leased items get a job (`tally_jobs`), `attempts + 1` and
   a lease (`TALLY_LEASE_S`, default 600 s); an expired lease puts them back (failed after 8).
   GET is used because the plan names it; the response is never cached.
4. **Results** (`POST /bridge/tally/jobs/{id}/result`, per item): created/altered/cancelled/
   exported → succeeded (a ledger links the customer; an export replaces `tally_masters`);
   `rejected` (ERRORS/LINEERROR/EXCEPTION) → failed with Tally's words turned into an action
   ("Tally has no ledger named “Export Sales”…"), never retried by itself; `unreachable` →
   pending with exponential backoff (ADR 0027 numbers), failed after 8; `in_doubt` →
   needs_attention, never re-sent by itself. Idempotent per job: the same body again answers the
   same (digest stored), a different one is 409. Items not reported go back to the queue. A late
   answer for an expired lease still counts for items no other job holds.
5. **Never twice into the books.** The bridge writes each item to its local job log before
   posting (write-ahead): a re-leased item it already did is answered from the log; one it was
   sending when it died is reported `in_doubt`. A person checks Tally's Day Book and either
   retries (raises `generation`; the bridge re-sends an in-doubt item only for a newer one) or
   marks it as already in Tally (`{confirm_in_tally: true}`, the manual twin).
6. **Masters export** (ledger, group, voucher type, stock item names) is queued when a bridge
   registers and the names are older than a day or missing, when sync is first turned on, and by
   `POST /integrations/tally/masters/refresh`. A customer whose generated ledger name already
   exists in Tally, or who is linked by hand (`party_ledgers`), is matched, never created, and its
   Tally ledger is never altered by us.

## Consequences

- Turning sync on doesn't back-fill history; records changed afterwards are sent.
- A note whose amount changes after its voucher reached Tally is not re-posted (voucher
  alteration is not verified, ADR 0118); its log entry stays succeeded and the change is logged.
- Rows per workspace grow with activity; they are the audit of what reached the books (retention
  with the workspace, ADR 0068).
