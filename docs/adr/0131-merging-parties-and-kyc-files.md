# 0131 · Merging duplicate parties; KYC files with expiry

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0074 (archive), 0075 (record framework), 0076 (notifications), 0078 (expiry
  reminders), 0079 (bank verification)
- Screens: PTY-09 (merge), PTY-03i and PTY-13 (KYC files, new dialog)

## Merge duplicate parties

### Decision

1. **Preview, then merge.** `GET /parties/{id}/merge-preview?into_party_id=` lists, for the
   duplicate (`id`) and the survivor (`into_party_id`): the field comparison and the value each
   field will take, how many records of each kind move (contacts, addresses, bank accounts, KYC
   files, credit limits, document rules, enquiries, quotations, orders, shipments, invoices,
   payments, messages, files, notes, tasks…), the conflicts that will be resolved, and blockers.
   `POST /parties/{id}/merge {into_party_id, fields?, reverify_bank_accounts?}` does it.
2. **One transaction, every reference.** Both parties are locked (in id order). Foreign keys to
   `parties.id` are **discovered from the schema** (SQLAlchemy metadata), so a module that adds a
   party reference later is covered without touching the merge; polymorphic references
   (`subject_type='party'` on comments, file links, interactions, tasks, follow-ups, outbound
   messages, notifications, approvals, feedback; tasks' `record_type`; memory items scoped to the
   party; intake's party link) are re-pointed too. The audit log and domain events are history and
   keep the old id.
3. **Fields.** Roles, email domains and tax ids are unioned. For the other profile fields the
   survivor keeps its value unless it has none (then the duplicate's) or the caller picks
   `fields: {name: "source"}`.
4. **Conflicts are resolved, not refused:** a second primary contact or default address of a kind
   becomes non-primary/non-default; a per-buyer document rule for a document type the survivor
   already has is archived; price-list buyer links that would repeat are dropped; a file linked
   to both parties keeps one link; a credit limit overlapping one of the survivor's (same source)
   is archived; a bank account identical to one of the survivor's (same currency and account
   number/IBAN) is archived.
5. **Verified bank details are not carried over silently.** A verified account was verified as
   belonging to the duplicate. Moving one is refused (409 `bank_reverification_required`) unless
   the caller sends `reverify_bank_accounts: true`; then each moved verified account becomes
   unverified, its details count as changed by the caller (cooling period restarts, ADR 0079) and a
   second person must verify it again before money moves (hard rule 2).
6. **Redirect.** The duplicate is archived with `merged_into_id` (and `merged_at`); redirects are
   kept flat (merging B, into which A was merged, into C points A at C). `GET /parties/{id}` of a
   merged party still answers with `merged_into_id` set; every write answers 409 `party_merged`
   with the survivor's id; restore is refused. Search and lookup find the survivor by the
   duplicate's former names. `party_merges` keeps who merged what, when, the field choices and the
   counts moved; both parties get an audit entry and the survivor a `party.merged` event.
7. **Who:** `master:write` and `records:archived` (owners and admins), not limited to entities
   (a merge re-points records of every entity). An entity's party can be merged away (the entity
   follows the survivor) but two entities' parties can't be merged (409 `merge_entities`).
   No un-merge.

## KYC files with expiry

1. `party_kyc_documents` (tenant): party, `kind` (trade licence, company registration, tax
   registration, import/export licence, bank letter, beneficial ownership, identity document,
   address proof, sanctions declaration, credit report, other), number, issuer, issuing country,
   issued/expiry dates, the file (`document_id`, uploaded through `/files` on the party), notes,
   archive/version. Kinds marked as expiring (licences, identity documents) need an expiry date.
2. **Status is computed**, never stored: `expired` (past expiry), `expiring` (within 30 days),
   `valid`. The party's KYC status is the worst of its live files (`none` without files):
   `GET /parties/{id}/kyc-documents` returns it with the files; `GET /kyc-documents?status=` lists
   expiring or expired files across parties for the compliance view.
3. **Reminders** reuse the registration pattern (ADR 0078 §4): `party_kyc.expiry` timers 60, 30, 7
   and 0 days before expiry at 09:00 workspace time, dedupe key per file + expiry date + offset (a
   new date re-schedules; archiving cancels). The handler (idempotent; stale timers do nothing)
   adds a task on the party (`record_type=party`, about the KYC file) and a
   `party_kyc.expiring|expired` event; the notification rule tells members who write master data
   (new notification kind `expiry_reminder`, also used for registration expiries).
4. Endpoints: `GET/POST /parties/{id}/kyc-documents`, `GET/PATCH/DELETE
   /parties/{id}/kyc-documents/{kyc_document_id}`; read `master:read`, write `master:write`;
   `If-Match`, `Idempotency-Key`, archive; a merged or archived party's files are read-only.

## Consequences

- A new table with a `parties.id` foreign key is merged automatically; one with a unique
  constraint over its party column must add its conflict rule to `PartyMergeService`.
- Notification preferences gain the `expiry_reminder` kind (migration 0070 extends the live
  CHECK).
