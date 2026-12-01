# 0037 · Clerk provisioning webhooks and master-data imports

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0009, 0016; BUILD_PROMPT §13 (Excel/CSV), §16 M1

## Clerk webhooks

1. `POST /api/v1/webhooks/clerk` verifies the Svix signature (ADR 0035 §2) with
   `AUTH_WEBHOOK_SECRET` and records the `svix-id` in `webhook_events`; a replay is a no-op.
   Handler errors return non-2xx so Svix retries; unhandled or incomplete events are `ignored`.
2. Every handler is an upsert, so duplicates and out-of-order delivery converge (Clerk's guidance).
   A membership event for an unknown organization creates the tenant from the embedded
   organization object.
3. **Roles never come from Clerk** (ADR 0009 §2). A new membership is `viewer`, except the
   organization's creator (`created_by`), who becomes `owner` when the workspace has no owner yet.
   `organizationMembership.updated` never changes our role; `.deleted` disables the membership.
4. Auth identities are linked under the provider name our token verifier reports
   (`AUTH_PROVIDER`), so webhook-created users can sign in immediately.
5. A tenant created from `organization.created` takes `country` and `base_currency` from the
   organization's `public_metadata` when present, else the ISO "unknown" codes `ZZ` / `XXX` until
   onboarding sets them. Gap: `TenantUpdate` can't change `country` yet (owned by the workspace
   module).

## Excel/CSV imports

1. `.xlsx` (openpyxl 3.1.5, read-only, values only) and CSV (UTF-8/UTF-16/cp1252, delimiter
   sniffed) only; `.xls`, `.xlsm` and anything else are refused. Limits: 5 MB, 5,000 rows,
   60 columns (settings).
2. **Deterministic first** (hard rule 6): multilingual header synonyms, a list of known-ambiguous
   headers ("Notify", "Contact", "Ref"...), and value sniffing (emails, phones, URLs, currency and
   HS codes). Only unmapped, weak or ambiguous columns go to the `import_column_mapping` reader
   (quarantined, ADR 0016; headers and sample cells are untrusted). An AI answer never clears a
   deterministic ambiguity unless it is ≥ 0.9 confident and picks one of the alternatives. AI
   proposals carry model and prompt version (hard rule 5). If the router defers, the deterministic
   proposal stands.
3. A person confirms the mapping. Rows are created through `PartyService`/`ProductService`, so
   audit and events match manual entry. Values are validated with the shared validators (country,
   currency, phone to E.164 using the party's country, email) and tax ids are typed by the
   country pack's validators (a "GSTIN / VAT No." column yields `GSTIN` or `VAT` per row).
4. **Dedupe reports, never merges:** tax id (normalised), business email domain (free mail
   excluded), then fuzzy legal name (legal forms stripped, ≥ 0.92) within the same country; also
   within the file. A duplicate row points at the existing record and changes nothing.
5. The whole confirmation runs in the request transaction. Very large files may need a background
   task later.
