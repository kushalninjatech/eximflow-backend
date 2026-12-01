# 0078 · Company profile, registrations and payment terms

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0012 (packs), 0052 (document rendering), 0022 (timers)

## Decisions

1. **Company profile on the tenant row**: legal and trade name, registered address, signatories
   (name, designation, optional member whose signature prints, exactly one default) and the object
   keys of the logo and letterhead. Brand images and signatures are validated from their bytes
   (PNG/JPEG header, dimensions, size cap, virus scan; `app/core/images.py`, no image library in
   the request path) and stored under the tenant's storage root. A signature belongs to the
   membership (`PUT /me/signature`), not the global user, because storage is tenant-scoped.
2. **Compose reads company setup.** With no shipper party, the seller is the company: legal name,
   registered address, and the registrations marked `print_on_documents` as its ids. The template's
   own logo wins, else the workspace logo; a workspace letterhead image replaces the logo+lines
   header unless the template sets letterhead lines. PI and invoice print the default company bank
   account of the document's currency; documents sign with the default signatory (and their
   signature image). The generated document's stored context/HTML therefore contains the printed
   account number — it is the document we send buyers (same protection as other generated files).
3. **Registrations are pack data.** `CountryPack.registrations` (new, optional) lists types beyond
   the tax ids; `registration_types()` = pack types + tax-id types + `OTHER` (free text). India adds
   AD code (14 digits, several), LUT (ARN), RCMC and AEO (`app/packs/in_/registrations.py`, shapes
   marked `TODO(verify)`). Numbers are normalised by the issuing country's pack; a type that
   expires needs an expiry date; single-instance types refuse a second live record.
4. **Expiry reminders**: timers `registration.expiry` at 60, 30, 7 and 0 days before expiry, 09:00
   in the workspace's time zone (dedupe key includes the expiry date, so a new date reschedules).
   The handler creates a task (dedupe key = timer key) and a `registration.expiring|expired`
   event; stale timers (archived, date changed) do nothing.
5. **Party tax ids** are validated by the party's country pack on create/update; `TAX`/`OTHER` are
   untyped and kept as written (imports use `TAX`, ADR 0037). Parties gain default Incoterm +
   place and a default payment term. `GET /parties?group_by=role|country|status` returns a board;
   `GET /parties/{id}/summary` aggregates open quotations/orders, shipments, receivables (finance
   only) and last contact with one query per module.
6. **Payment terms catalogue**: structured components (advance, LC sight/usance, D/P, D/A, open
   account, milestone) adding up to 100%, with generated wording. Quotations and sales orders
   store the term id **and a snapshot** (`payment_term_snapshot`) taken when it is set; a new
   quotation/order without terms takes the customer's default; an order from a quotation copies the
   quotation's snapshot. Archiving a term that parties use as their default is 409.
7. **Payments received** record our account they landed in (default of the currency unless chosen).

## Amendment A1 (2026-12-01): the record framework (ADRs 0074, 0075)

- **Registrations are a record subject** (`company_registration`; read `tenant:read`, write
  `settings:manage`). Their renewal tasks live on them (`record_type`/`record_id`), so the generic
  `/tasks` lists them, and they can carry files (the certificate) and notes. Migration 0042 adds
  the value to the subject CHECKs of `comments`, `file_links` and `interactions`; its downgrade
  removes what was recorded about registrations first.
- **Archive, ADR 0074 style.** Registrations, company and party bank accounts and payment terms
  use `ArchiveMixin`; `DELETE` archives them; lists hide archived rows and
  `?include_archived=true` needs `records:archived` (owners and admins). Archiving a payment term
  that parties use as their default is the shared 409 `has_dependents` (`ensure_no_dependents`,
  dependents = the parties, first names as refs).
- **Archived parties** (ADR 0079): their bank accounts and summary stay readable; adding,
  changing, archiving or verifying one of their accounts answers 409 `subject_archived` until
  the party is restored, like the party's other sub-records.
