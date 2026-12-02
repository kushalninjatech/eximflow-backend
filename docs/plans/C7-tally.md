# C7 · Tally sync (bridge identity, jobs, voucher building, the Windows bridge)

Branch `feat/tally-bridge` (Build 3 wave A). Migration `0060` (down `0057`). ADRs 0115–0118.
Scope: API_PLAN §14 Tally rows (TLY-01), CORE_PRODUCT_CHECKLIST §4.17, BUILD_PROMPT §12 (per-tenant
bridge keys: scoped, rotatable) and §13 (Tally), SCREEN_INVENTORY TLY-01. Builds on ADRs 0004
(ports), 0022 (timers), 0027 (outbox/backoff), 0066 (hardening), 0076 (event hooks), 0081 (paths),
0102–0105 (invoices, notes, allocations, packs).

## Shape

```
domain event (invoice.issued, invoice_note.*, payment.allocated/…_reversed, invoice.cancelled,
party.created/updated)  ──in-transaction hook (only when Tally sync is enabled)──▶
  timer `tally.reconcile` (due now, dedupe per event) ──worker──▶ reconcile the record:
  tally_sync_items (pull outbox: idempotency key, attempts, backoff, dependencies)
        ▲                                         │
        │ POST /bridge/tally/jobs/{id}/result     │ GET /bridge/tally/jobs (lease; payloads built
        │ (per-item outcomes, idempotent)         ▼  from current records + mappings, deterministic)
   connectors/tally-bridge (Windows service on the customer's PC) ──XML/HTTP──▶ Tally Prime :9000
```

Nothing calls Tally from a request handler (hard rule 4): the API only queues and leases; the
bridge pulls. Tally sits on the customer's machine, not on the internet.

## Tables (migration 0060, forced RLS on every table)

| Table | Holds |
|---|---|
| `tally_bridge_keys` | per-tenant bridge API keys: public `key_id`, SHA-256 of the token, label, status, `expires_at` (rotation overlap), revoked by/at, last used at/IP, the bridge that registered with it |
| `tally_bridges` | one row per machine: name, bridge version, Tally version, open companies, registered/last seen |
| `tally_settings` | one row per workspace (`version`): enabled, Tally company, sync-from date, ledger mapping (sales, credit/debit note, bank + per-bank-account, bank charges, forex gain/loss, round-off, tax), voucher types, party ledger naming template + groups, party ledger overrides, FX rate source/age, currency mode |
| `tally_masters` | names exported from Tally (ledgers, groups, voucher types, stock items) for the mapping screen |
| `tally_party_ledgers` | party → Tally ledger name (created by us or matched), last synced party version |
| `tally_jobs` | leases: bridge, leased/expires/completed, result digest (idempotent results) |
| `tally_sync_items` | the sync log and queue: kind, source record, revision, idempotency key, status, attempts, next attempt, dependency, built payload, Tally voucher id/number/type/date, readable error |

Cross-tenant key lookup: `tenant_for_tally_bridge_key(text)`, SECURITY DEFINER owned by the
scheduler role, returns a tenant id only (ADR 0009 §6 / 0035 §4 pattern).

## Endpoints

| Method + path | Who | Screen |
|---|---|---|
| `GET /integrations/tally` | finance:read | TLY-01 status: enabled, company, bridges (last seen, versions, companies), keys summary, counts per status, last success, masters synced at |
| `GET /integrations/tally/mappings` | finance:read | TLY-01 mapping + Tally names to pick from; `ETag` |
| `PUT /integrations/tally/mappings` | finance:write, `If-Match` | TLY-01; re-queues items that waited for a mapping |
| `GET /integrations/tally/sync-log?status=&kind=&cursor=` | finance:read | TLY-01 sync log (paged, newest first) |
| `POST /integrations/tally/sync-log/{tally_sync_item_id}/retry` | finance:write or integrations:manage | TLY-01 errors and retry |
| `POST /integrations/tally/masters/refresh` | finance:write or integrations:manage | TLY-01 "refresh from Tally" (queues an export) |
| `GET/POST /integrations/tally/bridge-keys` | integrations:manage | TLY-01 keys (token shown once on create) |
| `POST /integrations/tally/bridge-keys/{bridge_key_id}/rotate` | integrations:manage | new key shown once; the old one keeps working for the overlap |
| `POST /integrations/tally/bridge-keys/{bridge_key_id}/revoke` | integrations:manage | immediate |
| `POST /bridge/tally/register` | bridge key | the bridge says hello (machine, versions, companies) |
| `GET /bridge/tally/jobs?limit=` | bridge key | lease work |
| `POST /bridge/tally/jobs/{tally_job_id}/result` | bridge key | per-item outcomes (+ exported masters) |

Bridge routes take `Authorization: Bearer eftb_<key_id>.<secret>` and nothing else (no user JWT,
no user route accepts the key). Per-key rate limit; refused keys count towards the per-IP auth
failure limit (ADR 0066).

## Bridge protocol (the contract; JSON, money as decimal strings)

Lease response:

```json
{"jobs": [{"id": "<uuid>", "company": "Meridian Exports Pvt Ltd",
           "lease_expires_at": "2026-12-02T10:10:00Z",
           "items": [<item>, ...]}],
 "poll_after_s": 30}
```

`company` is null while no company is mapped (names exports only, before sync is on): Tally's
current company is used then. Every item carries `generation` (0, raised when a person presses
Retry): the bridge re-sends an item it reported `in_doubt` only for a newer generation.

Items (`op` selects the shape; the bridge refuses unknown ops):

```json
{"id": "<uuid>", "op": "ledger.upsert",
 "ledger": {"name": "Rhein Chemie GmbH", "action": "create", "parent": "Sundry Debtors",
            "mailing_name": "Rhein Chemie GmbH", "address": ["Industriestr. 5", "Köln"],
            "country": "Germany", "state": null, "pincode": "50667",
            "email": "ap@example.test", "bill_wise": true}}
{"id": "<uuid>", "op": "voucher.create",
 "voucher": {"type": "Sales", "number": "INV/26-27/0001", "date": "2026-11-20",
             "narration": "…", "entries": [
               {"ledger": "Rhein Chemie GmbH", "side": "debit", "amount": "1036335.00",
                "is_party": true,
                "bills": [{"name": "INV/26-27/0001", "type": "New Ref", "amount": "1036335.00"}]},
               {"ledger": "Export Sales", "side": "credit", "amount": "1036335.00",
                "is_party": false, "bills": []}]}}
{"id": "<uuid>", "op": "voucher.cancel",
 "cancel": {"type": "Sales", "number": "INV/26-27/0001", "date": "2026-11-20",
            "narration": "Cancelled in EximFlow: …"}}
{"id": "<uuid>", "op": "masters.export",
 "export": {"kinds": ["ledger", "group", "voucher_type", "stock_item"]}}
```

`ledger.action` is `create` or `alter` (alter uses the existing name). Amounts are positive with
`side`; the bridge applies Tally's sign convention (debit → `ISDEEMEDPOSITIVE` Yes, negative
`AMOUNT`). Bill `type` is `New Ref` or `Agst Ref`.

Result body:

```json
{"items": [{"id": "<uuid>", "outcome": "created|altered|cancelled|exported|rejected|unreachable|in_doubt",
            "tally_id": "123", "counters": {"created": 1, "altered": 0, "errors": 0, …},
            "line_errors": ["…"], "message": "…",
            "masters": {"ledger": [{"name": "…", "parent": "…"}], "group": […], …}}]}
```

- `created|altered|cancelled|exported` → succeeded; `rejected` (Tally said ERRORS/LINEERROR/
  EXCEPTION/STATUS 0) → failed with a readable message, no automatic retry; `unreachable` (Tally
  not running, company not open, timeout before sending) → retried with backoff, failed after 8;
  `in_doubt` (the bridge sent it but has no answer) → needs attention, never re-sent by itself.
- The same result posted twice answers the same; a different result for a completed job is 409.
  Items the bridge didn't report (it was stopping) go back to the queue at once.
- An expired lease puts its items back to pending; the bridge's local job log (item id → outcome)
  answers a re-leased item without posting it again.

## Voucher building (pure, deterministic, Decimal)

- Sales voucher (commercial invoice, issued): Dr party (bill `New Ref` = invoice number), Cr sales.
- Credit/debit note: party Cr/Dr (`Agst Ref` invoice), note ledger, tax part to the tax ledger (the
  pack names it: IN "GST").
- Receipt (one per live allocation): Dr bank (what the bank credited, in base currency), Dr bank
  charges, Cr party (`Agst Ref` invoice) at the invoice's booking rate, forex gain/loss for the
  difference, round-off for a residue in base-only receipts.
- Base currency posting: amounts in the workspace's base currency; a foreign invoice is booked at
  one rate (most recent live rate on/before the invoice date within the configured age, source
  preference as ADR 0103); its notes and receipts reuse the rate the sales voucher recorded. Bill
  side amounts telescope (`V(cumulative after) − V(cumulative before)`), so a fully settled
  invoice nets to exactly zero in Tally. Foreign-currency vouchers in Tally are `TODO(verify)`.
- Cancelled invoice/note, reversed allocation: if its voucher reached Tally → `voucher.cancel`
  (after the original); if not sent yet → the item is cancelled.
- A missing mapping or rate never invents a value: the item waits with a readable message and is
  re-queued when the mapping is saved.

## connectors/tally-bridge

Separate package (own pyproject, tests, README; `app/` never imports it): config, EximFlow API
client (HTTPS, backoff, key never logged), Tally client (XML over HTTP, localhost:9000 by default,
UTF-16 by default), XML builders/parsers (recorded fixtures), small local job log (SQLite: item id,
outcome, Tally id, timestamps; pruned), runner, Windows service packaging notes (PyInstaller +
WinSW), code signing as an owner step.

## Tests

- unit: token format/hash/parse, voucher builder (parametrised, telescoping property tests),
  error mapping, schemas, endpoint auth via overrides; bridge: XML builders/parsers vs fixtures,
  job log, runner with fakes.
- integration (Docker): RLS on every table, keys (create/rotate overlap/revoke/expired/other
  tenant), a tenant A key can never lease tenant B's jobs, register, lease/expiry, idempotent
  results, failure paths, mappings If-Match, sync log paging/filters, retry, permissions,
  event → timer → item for each source kind.
- e2e: the bridge against a fake Tally HTTP server and the API test client: invoice → job →
  voucher XML → CREATED → result → sync log success; LINEERROR → failed with a readable message →
  retry → success.

## Risks / verify

- Forex vouchers, `ISBILLWISEON`, exact LINEERROR texts, collection export response shape,
  encoding, voucher numbering with automatic numbering, GST ledger details: `TODO(verify)` on a
  real Tally Prime (ADR 0118 lists them with sources).
