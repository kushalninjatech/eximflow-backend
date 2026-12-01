# 0074 · Records are archived, not deleted

- Status: accepted
- Date: 2026-12-01
- Amends: ADR 0006 §5 (`deleted_at` becomes `archived_at`)

## Context

Trade records are evidence: a customer who placed an order three years ago, the product on a
shipped invoice, the contact a document was sent to. Deleting them breaks history, audits and
foreign keys; soft-deleting them under the name `deleted_at` made the code and the API promise
something it didn't do. The product plan (API_PLAN §0 rule 1) settles it: `DELETE` archives, and
refuses while live work depends on the record.

## Decision

1. **One column name.** Every `deleted_at` column is renamed `archived_at` (parties, contacts,
   products, shipments, document templates, rule packs) in migration 0041; `SoftDeleteMixin` is now
   `ArchiveMixin`. Partial "live" unique indexes keep working (Postgres binds index predicates to
   the column, not its name).
2. **`DELETE` archives.** Parties, contacts, party addresses, products, rule packs, document
   templates, saved views, tasks, comments and file links: `DELETE` sets `archived_at`, records an
   audit entry (`action=archive`, field change `archived_at`) and an event (`<kind>.archived`).
   Party addresses and saved views were hard-deleted before; they gained `archived_at`.
3. **409 with the blockers.** Archiving a party or a product is refused while open work uses it,
   with `details = {code: "has_dependents", dependents: [{subject_type, label, count, refs[≤5]}]}`
   (W-04 lists them). "Open" means not finished or cancelled: requirements not lost/cancelled,
   draft/sent quotations, sales and purchase orders not closed/cancelled, open or partly paid
   invoices, shipments not archived and not in a terminal stage (parties: as customer, shipper,
   consignee or notify party; products: on an open document's lines or a live shipment's lines).
   Finished work never blocks: it keeps its link and the archived record stays readable.
4. **Hidden, not gone.** Lists hide archived records; `?include_archived=true` shows them to
   holders of the new `records:archived` permission (owners and admins). `GET /{resource}/{id}`
   still returns an archived party or product (records that used it link there), with
   `archived_at` set. Writes to an archived record's sub-resources return 409.
5. **Restore.** `POST /parties/{id}/restore`, `/parties/{id}/contacts/{cid}/restore`,
   `/products/{id}/restore`, `/rule-packs/{id}/restore`, `/document-templates/{id}/restore`,
   `/tasks/{id}/restore`. Restoring re-checks uniqueness (a SKU, rule-pack code or template key
   taken meanwhile is a 409).
6. **Not records, so not archived:** `DELETE` on a shipment line (part of the shipment aggregate,
   through the coordinator), a requirement waiver, an extraction threshold (reset to default), a
   view preference (reset), a tracking subscription (stop tracking), an integration (disconnect)
   and a task checklist line keep their meaning. Transactions are cancelled through their
   transitions with a reason, never archived.

## Consequences

- Other branches that still write `deleted_at` or use `SoftDeleteMixin` fail fast at merge (mypy
  and `alembic check`), not silently.
- The dependents check counts per kind and samples five references, so it stays cheap on large
  workspaces; the archive itself is a single-row update under the record's row lock.
