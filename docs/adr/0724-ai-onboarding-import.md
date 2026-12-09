# 0724 · AI onboarding import: old documents into proposed records

- Status: accepted
- Date: 2026-12-09
- Extends: ADR 0080 (AI feature switches), ADR 0106 (import wizard), ADR 0067 (field encryption),
  ADR 0130 (entities), ADR 0013 Amendment 2 (low-cost routing), ADR 0214 (AI allowance),
  ADR 0006 (no Postgres enums, forced RLS)
- Ticket: #663 (epic E05), the contract of the onboarding import. Screen IMX-05.

## Context

Switching cost keeps exporters on Expodite or Excel (owner, 2026-12-09). A new customer uploads
what they already have (invoices, proformas, packing lists, shipping bills as PDF or scans; Excel or
CSV sheets; Tally masters; a Zoho export) and EximFlow proposes their workspace: parties, products,
the company's registrations and bank accounts, numbering series. Nothing is created until a person
accepts it. Masters and setup only; no historic transactions. The work is split into parallel
tickets; this one lands the shared contract: migration 0736 (three forced-RLS tenant tables), the
value sets (`app/core/onboarding_constants.py`), schemas, repositories, handler interfaces with
working stubs, the AI switch and this ADR. No route and no worker.

## Decision

1. **Spreadsheets reuse the import wizard.** A spreadsheet in a batch becomes a normal `imports`
   row (IMX-02, ADR 0106) linked from the batch file (`import_id`). Proposals are only for
   documents (PDF, images) and Tally XML. The spreadsheet path, the Tally path and manual entry
   are the manual twin and work with AI off.
2. **Own tables, not `import_rows`.** A document yields several records of several kinds with
   evidence, so proposals live in `onboarding_proposals`. Party and product values use
   `ImportField` keys (`PROPOSAL_FIELDS`), so accepting goes through `PartyImporter` and
   `ProductImporter`: the wizard's validation, dedupe, audit and events.
3. **Proposal lifecycle.** Readers write `raw` proposals (one per file and record); consolidation
   folds them into `proposed` ones (the raw rows it folds become `merged` and point at them); a
   person ends each `proposed` one as `created`, `linked` (an existing record is the same; nothing
   is written to it) or `rejected`.
4. **Kinds:** `party` (buyers, suppliers, consignees, notify parties, with one contact and one
   address), `product`, `company_registration`, `company_bank_account`, `numbering_series`. No
   separate contact kind: party proposals carry contact fields, as the party import does.
5. **Bank values never go to a model** (router redaction stays). Company bank accounts come only
   from deterministic parsing of the document's text layer (#688). A bank proposal's `values`,
   `edits` and `evidence` are encrypted at rest (ADR 0067, per-row predicate
   `kind == 'company_bank_account'`); encrypted columns are never queried by value.
6. **AI switch `onboarding_import`** ("Read old documents into your setup"), off for the
   deployment (`AI_ONBOARDING_IMPORT_ENABLED=false`) until #691 records a passing accuracy gate.
   Not in `SHADOW_FEATURES` (asking for shadow means off): proposals are never acted on without a
   person, so the gate is the switch.
7. **Per-batch AI budget.** Each batch copies `ONBOARDING_BATCH_BUDGET_USD` (default USD 5.00) at
   creation; #687 stops calling models when the next call could pass it (the file becomes
   `needs_manual`, reason `budget_reached`). Not metered against the AI allowance (ADR 0214) in V1.
8. **Batches are workspace-level** (not entity-scoped, ADR 0130): masters are workspace-wide;
   registrations and bank accounts are created through their services, which pick the entity as
   manual entry does.

Untrusted files are data, never instructions: only quarantined readers see file content, their
output is typed, each value quotes the source verbatim, and nothing is created without a person.

## The tickets (milestone V1)

| # | Wave | What |
|---|---|---|
| #663 | 0 | Contract: tables, models, schemas, repositories, handler interfaces + stubs, switch, ADR |
| #682 | 1 | API: create batch, upload, list/get, file content, close; worker dispatcher |
| #684 | 1 | Spreadsheets (→ IMX-02 import) and Tally XML masters (→ proposals), no AI |
| #687 | 1 | AI reading of PDFs and scans into raw proposals; per-batch cost cap; AI-off path |
| #688 | 1 | The company's own bank accounts from document text (rules only; encrypted) |
| #689 | 1 | Consolidation: merge, validate, duplicates, registrations, numbering, batch summary |
| #690 | 1 | Review API: edit, accept through the normal services, link, reject, bulk |
| #691 | 2 | Eval suite + recorded accuracy gate; switch on for the deployment when it passes |
| #692 | 2 | Template candidates handed to template-from-sample (#662) |

## Consequences

- Later tickets replace a stub's body and keep its signature (`handlers.py`, the three readers,
  `company_facts.py`, `validation.py`, `consolidate.py`); changing one needs the orchestrator.
- `ai_feature_settings.feature` gains `onboarding_import`; the downgrade deletes those rows and
  removes exactly that value.
- Tenant rows reference `tenants` with ON DELETE CASCADE, as the contract specifies.
