# 0031 · Canonical field registry, evidence boxes and field review

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §4 principle 3, §8.2, §9.3, §9.4, hard rule 5, ADR 0017

## Decision

1. **Registries are product definitions, seeded by migration.** `document_types` (35 global types
   for imports and exports: PO, PI, CI, PL, BKG, SI, VGM, BL draft/final, SWB, AWB, CMR, arrival
   notice, delivery order, freight invoice, CoO non-preferential/preferential, health,
   phytosanitary, fumigation, NWPD, non-radiation, DGD, MSDS, CoA, inspection, insurance, LC MT700,
   LC amendment, draft, beneficiary certificate, payment advice, cargo tracking note, customs
   declaration, other) and `canonical_fields` (132 keys: schema_v0's 32 plus parties, references,
   lines, equipment, DG, certificates, insurance, MT700 tags, payments, customs). They are global,
   app role read-only, and seeded in migration 0013 rather than by the reference seed loader
   (ADR 0017), because code depends on their exact rows (foreign keys, normalisers) and they carry
   no third-party licence. Changes are migrations.
   - India-only types (shipping bill, e-BRC, FIRC) are left to the `IN` pack (`pack_code`).
   - Each field has a data type, a deterministic normaliser name, a master-data source, a display
     group, and flags for table rows, high stakes (second opinion, §8.2 step 5) and sensitivity.
2. **Normalisers are deterministic and never guess** (`app/core/field_normalizers.py`). Ambiguous
   numeric dates (03/04/2026) are rejected; country and port names that need a lookup normalise to
   null and are resolved against master data later. Quantities carry a Rec 20 unit (KGM, MTQ).
3. **Evidence boxes come only from matching** (`app/core/evidence.py`). A quote is located among
   the page's words after normalising case, whitespace, line breaks, hyphenation, dashes and quotes.
   There is **no fuzzy matching**: a quote that isn't on the page gives no box, so a model can't
   make a misread look grounded. Boxes a model proposes are never stored. Matches inside a word are
   flagged as not aligned and don't count towards auto-accept.
4. **Field status.** `auto_accepted` requires a calibrated threshold, confidence at or above it, no
   failed validator and an aligned evidence box; otherwise `needs_review`. A database constraint
   also requires confidence, model and prompt version on every auto-accepted row. A person's
   confirmation makes a field `confirmed`; a changed value makes it `corrected`; entering the same
   normalised value counts as a confirmation. AI re-extraction never overwrites confirmed or
   corrected fields.
5. **Feedback.** Every confirmation or correction writes a `field_corrections` row (previous and
   new value and normalised value, previous status, reason, and the AI's confidence, model, prompt
   version and run) plus an audit entry and a domain event, in one transaction. The approvals
   module's general `feedback` table (built in parallel) will absorb these rows when merged;
   `field_corrections` keeps the field-specific provenance recalibration needs.
6. **Concurrency.** `document_fields.version` is the ETag; correcting or confirming an existing
   field requires `If-Match` (428/412). A value the AI didn't find can be added without one (a
   race hits the unique key and returns 409).
7. **Sensitive values.** Fields flagged sensitive (bank accounts) are masked to their last four
   characters for people without `finance:read`, and their values never enter audit changes.

## Consequences

- Until calibration thresholds exist (M4 evals), every AI field needs review, by design.
- Two quotes of a common token ("USD") box the first occurrence; extraction prompts should quote
  enough context to be unique.
