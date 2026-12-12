# 0395 · Accounting sync for Zoho Books, Xero and QuickBooks Online: one port, direct OAuth

- Status: accepted
- Date: 2026-12-04
- Implements: BM-178, E10 #323 (SET-13 integrations; accounting page modelled on TLY-01)
- Builds on: ADR 0004 (ports), 0042 (timer retries and parking), 0067 (field encryption), 0076
  (in-transaction event hooks), 0108 (Composio toolkit pinning), 0112 §7 (opening-balance imports), 0116-0117 (Tally sync
  items), 0123 (booked exchange rate), 0147 (work written with the change that causes it)

## Context

Exporters who keep their books in Zoho Books, Xero or QuickBooks Online need what Tally users get
(ADR 0116): every issued invoice, credit and debit note, receipt and cancellation appears in their
books once, correctly mapped, with a readable log when something fails. EximFlow has no general
ledger (SCOPE §5); it pushes documents and never pulls journals. Unlike Tally, which is reached
by a bridge that pulls, these are cloud APIs we push to through the outbox (hard rule 4).

Two transports were possible: Composio toolkits (as Gmail, Outlook and WhatsApp are, ADR 0108) or
each vendor's own OAuth 2.0 API.

## What the current documentation says (read 2026-12-04)

Composio toolkit pages (`docs.composio.dev/toolkits/<slug>`; the full action list was read from
each page's source):

| Toolkit | Version | Auth | Contacts | Invoice | Credit note | Payment | Void | Accounts / taxes / items |
|---|---|---|---|---|---|---|---|---|
| `zoho_books` | `20261119_00` | OAuth 2.0; managed or own app | `ZOHO_BOOKS_CREATE_CONTACT`, `_UPDATE_CONTACT` | `_CREATE_INVOICE` | `_CREATE_CREDIT_NOTE` | `_CREATE_CUSTOMER_PAYMENT` | `_VOID_INVOICE`; no credit-note void (only `_DELETE_CREDIT_NOTE`); payments only deletable | `_LIST_CHART_OF_ACCOUNTS`, `_LIST_TAXES`, `_LIST_ITEMS` |
| `xero` | `20261120_00` | OAuth 2.0, **own app only** (no Composio-managed app) | `XERO_CREATE_CONTACT`, `_UPDATE_CONTACT` | `_CREATE_INVOICE` | `_CREATE_CREDIT_NOTE` | `_CREATE_PAYMENT` | via `_POST_INVOICE_UPDATE` / `_UPDATE_CREDIT_NOTE` (status), `_DELETE_PAYMENT` | `_LIST_ACCOUNTS`, `_LIST_TAX_RATES`, `_LIST_ITEMS` |
| `quickbooks` | `20261120_00` | OAuth 2.0; managed or own app | `QUICKBOOKS_CREATE_CUSTOMER`; **no customer update** | `_CREATE_INVOICE` | `_CREATE_CREDIT_MEMO` | `_CREATE_PAYMENT` | **none**: no void or delete for invoices, credit memos or payments | `_QUERY_ACCOUNTS`, `_QUERY_ITEMS`; **no tax-code list** (only `_GET_TAX_RATE` by id) |

Vendor APIs (each is OAuth 2.0 authorization code with refresh tokens):

- Zoho Books API v3 — OAuth: <https://www.zoho.com/books/api/v3/oauth/> (scopes
  `ZohoBooks.<module>.<op>`, access tokens one hour, refresh tokens until revoked, per-data-centre
  accounts domain); invoices incl. `POST /invoices/{id}/status/void`:
  <https://www.zoho.com/books/api/v3/invoices/>; credit notes incl.
  `POST /creditnotes/{id}/status/void`: <https://www.zoho.com/books/api/v3/credit-notes/>.
- Xero Accounting API — OpenAPI `xero_accounting.yaml` v21.0.0
  (<https://github.com/XeroAPI/Xero-OpenAPI>): `/Contacts`, `/Invoices` (status `VOIDED`,
  `CurrencyRate`), `/CreditNotes`, `/Payments`, `/Accounts`, `/TaxRates`, `/Items`; OAuth 2.0
  guide: <https://developer.xero.com/documentation/guides/oauth2/auth-flow>.
- QuickBooks Online Accounting API — invoice void (`POST /v3/company/{realmId}/invoice?operation=void`,
  body `Id` + current `SyncToken`): entity reference
  <https://developer.intuit.com/app/developer/qbo/docs/api/accounting/all-entities/invoice>;
  OAuth 2.0: <https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0>.
  The Intuit reference pages render client-side and could not be read as text, and Intuit's
  2016 blog post on voiding invoices (host `blogs.a.intuit.com`) no longer resolves, so the void
  operation is known only from search summaries of it (checked 2026-12-04).
  The adapter ticket re-reads them (TODO(verify) below).

## Decision

1. **Transport: direct OAuth 2.0 per vendor, not Composio.** Composio's QuickBooks toolkit cannot
   void anything, update a customer or list tax codes, and its Zoho Books toolkit cannot void a
   credit note, so the toolkits do not cover "contacts, invoices, credit notes, payments and
   voids" for all three; Xero has no Composio-managed app either, so we would register our own
   Xero app in both cases. Each adapter (separate tickets) calls the vendor API with `httpx`
   (already a dependency: **no new dependency**). Tokens (access + refresh, as one JSON blob) are
   stored in `accounting_connections.credentials_ref`, encrypted at rest with the field
   envelope (ADR 0067; registered for the column in `app/models/__init__.py`), bound to tenant,
   table and column. The column is never logged, never returned by an API, and `ConnectionRef`
   keeps it out of `repr`. Should Composio later cover the gaps, an adapter can switch to it
   without anything above the port changing; `credentials_ref` then holds the connected-account
   id.
2. **The port** (`app/clients/accounting/base.py`, ADR 0004): `AccountingProvider` with
   `upsert_contact`, `create_invoice`, `create_credit_note`, `record_payment`, `void_document`,
   and `list_accounts` / `list_tax_rates` / `list_items` for the mapping screen. DTOs are frozen
   dataclasses with `Decimal` money and ISO 4217 currency; every document DTO carries its sync
   item's idempotency key so an adapter can pass it on where the vendor accepts one. Three
   errors: `AccountingAuthError` (reconnect needed), `AccountingValidationError` (refused, with a
   readable message), `AccountingUnavailableError` (retry). The in-memory fake is used by tests;
   the factory (`ACCOUNTING_PROVIDER_MODE=live|fake`) refuses `fake` outside development and
   test.
3. **One ledger at a time.** One connection row per workspace and provider; at most one that is
   not `disconnected` per workspace (partial unique index), and none while Tally sync is on.
   The service checks first and answers 409 `accounting_already_connected`; the index catches a
   race and is answered with the same 409. Reconnecting the same provider refreshes its
   credentials.
4. **Sync items** (`accounting_sync_items`) follow ADR 0116's model: one row per thing to do in
   the books, idempotency key `"{provider}:{record_type}:{record_id}:{action}:{record_version}"`,
   status `pending → sending → done | failed`, `waiting` with a readable reason (a missing
   mapping or rate, a provider that needs reconnecting, a document a person must check), or
   `cancelled` (never sent; kept as the log). Payloads are built when sent, from the
   current records and mapping (`build`), so a fixed mapping sends the fixed document.
   - record types: `contact` (a customer, pushed when its first document needs it and updated
     when it changes after that), `invoice`, `credit_note`, `debit_note` (pushed as an invoice
     for the extra charge), `payment` (one per live allocation).
   - a create exists once per record, whatever its version later becomes (an invoice's version
     moves with every payment); the key keeps the version it was queued at.
   - cancelled or undone records: a create the provider **certainly** does not hold (never
     attempted, or refused outright — `provider_rejected` or `needs_reconnect` — on its only
     attempt) is marked `cancelled` with `cancelled_before_sent` and kept as the log (as Tally
     does, ADR 0116), never deleted. Any other create — `done`, `sending`, or one whose attempt
     went unanswered (`AccountingUnavailableError`: a timeout may come after the provider wrote
     the document), including one that ended `failed` after every attempt — may be in the books,
     so it gets a `void` item. The void is built once the create is `done` with the provider's
     id; while the create is still being retried (under the same idempotency key, so the
     provider returns what it made or makes it) or waits, the void waits behind it; if the
     create ended `failed`, nobody knows whether the document exists, so the void waits with
     `outcome_unknown` for a person to check the books. A void that finds nothing to void is
     `cancelled` too. This errs towards a void: an invoice EximFlow cancelled must never stay
     live in the customer's books.
   - opening-balance imports (`imported_records`) never get items, nor do notes or receipts
     against them (they are already in the books, typed in by the customer, and we hold no
     document id to post against). The same holds for invoices finalised before the connection
     was made (`finalized_at < connected_at`): they are presumed to be in the books already, so
     pushing them, or their notes and receipts, could book them twice.
5. **Currency.** A document goes in its own currency with EximFlow's exchange rate: the invoice's
   booked rate (ADR 0123) for the invoice and its notes; for a receipt, the rate the bank
   converted at, else the recorded rate on or before the value date (31 days). A foreign document
   without a rate waits ("record the rate"); the provider's own rate is never used.
6. **Mapping** (`accounting_mappings`, per provider): accounts (`export_sales` for customers
   abroad, `domestic_sales` at home, `credit_notes`, `debit_notes`, `bank_charges`), taxes (the
   invoice's tax treatment code, `default` without one), items (`sales`, required for QuickBooks
   whose invoice lines need an item; TODO(verify) in its adapter ticket) and bank accounts (the
   company bank account id, `default` as the fallback). A missing one makes the item wait with
   a message naming it, e.g. "Map the 'Export sales' account to a Xero account."
7. **Triggers: the same domain events as Tally, the same way.** The ADR 0076 hook
   `accounting.sync` (installed beside Tally's at API and worker start-up) sees Tally's events
   and, only while books are connected, schedules an `accounting.reconcile` timer due now for the
   event's record (deduped per event), in the event's transaction: a rolled-back change schedules
   nothing. The timer dispatcher runs the reconcile in the worker; a failure is retried with
   backoff and parked for a person after the last attempt (ADR 0042), so a transient error
   never loses a record's items (many records get no later event to put them right). Running a
   reconcile twice changes nothing.
8. **Sending is the next ticket**: a dispatcher takes due `pending` items, marks them `sending`,
   sends each through the port as an outbox item keyed by the item's idempotency key, and records
   the outcome with `apply_result` (done; refused → failed with the provider's words;
   unreachable → retried with backoff, failed after 8 attempts; auth → waiting and the
   connection marked `needs_reconnect`, audited and announced as `accounting.needs_reconnect`
   like connecting and disconnecting).

## Consequences

- Nothing above `app/clients/accounting` knows a vendor; adapters plug in per ticket.
- We register and maintain three OAuth apps (Zoho, Xero, Intuit) and their redirect URIs; refresh
  tokens rotate (Xero, Intuit), so an adapter writes the new token blob back on every refresh.
- Payments against invoices finalised before connecting are not pushed; the person records them
  by hand. A later ticket may offer "push older invoices from <date>" with a duplicate check.
- A cancelled record whose create went unanswered is sent and then voided (a voided document in
  the books), or left for a person (`outcome_unknown`); the accounting page (API ticket) needs a
  way to resolve such an item once checked.
- **Follow-up (Tally side):** the one-ledger rule is enforced from the accounting side only:
  connecting cloud books while Tally sync is on is refused, but turning Tally sync on while cloud
  books are connected is not, because Tally code was out of scope here. The Tally settings
  service should refuse it with the same 409 `accounting_already_connected`.

## TODO(verify) for the adapter tickets

- QuickBooks: the void operation for invoices, credit memos and payments, and how bank charges on
  a short receipt post, against Intuit's current reference.
- Zoho Books: per-data-centre API domains and the `organization_id` parameter on every call.
- Xero: whether `Idempotency-Key` is honoured on every POST we use; rotating refresh tokens.
- All three: how a receipt's bank charges are best posted (a separate expense line or a
  discount) — the DTO carries them separately with their mapped account.

## API and sending (#329, 2026-12-10)

- **Routes** under `/api/v1/integrations/accounting/{provider}` mirror Tally's (status, mapping
  with `If-Match`, sync log, retry) plus `connect`, `callback`, `options` and `DELETE`.
  `finance:read` reads status, mapping and log; `integrations:manage` connects, lists the
  provider's names, maps, retries and disconnects. Status of a provider never connected is
  `not_connected` (no 404), so the page can offer "Connect".
- **OAuth.** The OAuth port (`app/clients/accounting/oauth.py`: consent URL, code exchange,
  revoke; fake for development and test, vendor adapters in their tickets) sits beside the
  provider port. `connect` returns the consent URL with a `state` sealed by the field-encryption
  key-encryption key (AES-GCM, ADR 0067: forged or altered states fail; nothing readable), bound
  to provider, workspace and member, valid 10 minutes. The unauthenticated callback opens the
  state, checks the member still holds `integrations:manage` in that workspace, spends the
  state's nonce in the workspace's own transaction (a row in `idempotency_keys` until the state
  expires: no Redis dependency, and a replay is refused), exchanges the code outside any
  transaction, stores the tokens encrypted and redirects to
  `{WEB_APP_URL}/integrations/accounting/{provider}?connected=1`, or `?error=<code>`
  (`oauth_state_invalid`, `oauth_denied`, `oauth_exchange_failed`,
  `accounting_already_connected`, `oauth_failed`), never a trace. The redirect URI is the
  callback route's own URL. States, codes and tokens are never logged. The callback is limited per
  IP like webhooks.
- **Disconnect** forgets the tokens and keeps the log, commits, then revokes the tokens at the
  provider (best effort, after the response's transaction; never under the connection's lock).
- **Options** read the provider's accounts, tax rates and items in the request: a read, nothing
  written in the books, so not an outbox side effect.
- **Status** counts `done_today` from midnight in the workspace's time zone.
- **Mapping** ETag is the connection's `version` (bumped on every mapping write). Saving requeues
  items waiting with `mapping_missing`; one still incomplete waits again with its reason.
- **Sending.** A beat scan (every minute) fans out one task per workspace; it turns due `pending`
  items whose document can be built into `sending`, each with one `accounting.push` outbox item
  keyed by the item's idempotency key. Every later send of the same item (after a person's
  retry) is a new outbox item keyed `<key>#<random suffix>`, cut to the column's 200 characters:
  a key derived from the attempt count could repeat (an item can go back to waiting without an
  attempt), and an existing key would leave the item `sending` with nothing to send it, so a
  taken key fails the whole run instead. The provider always gets the item's own key, so it
  books a re-sent document once. An item left `sending` with no outbox item still to send it
  (the outbox gave up) can be retried by a person, and the next run fails it visibly
  (`provider_unreachable`) if nobody does. The outbox action sender builds the document again from current
  data, calls the port and records the answer: done with the provider's id; refused → `failed`
  with the provider's words; sign-in refused → the item waits, the connection is
  `needs_reconnect` and the people with `integrations:manage` get an `integration_failed`
  notification; unreachable → the outbox retries with its own backoff and the item is `failed`
  after the outbox's last attempt. The sender is wired whenever provider adapters can be built.
- **Hard rule 2.** Pushing the workspace's own documents into its own books is not "leaving the
  company" (as with Tally): no approval per item.
