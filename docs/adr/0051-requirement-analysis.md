# 0051 · Requirement analysis (Orders "AI analysis")

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §8.3, §16 M8; ADR 0023-0025, 0032

## Decision

`RequirementAnalysisService` (`app/services/requirement_analysis_service.py`) implements the
RequirementGraph as plain code, triggered by intake for new RFQs (after the card is committed) and
by `POST /orders/requirements/{id}/analyse`; the latest result is one row per requirement in
`requirement_analyses` (`GET .../analysis`).

1. **Extraction** by the `requirement_extract` reader (fast tier): every field has `stated`,
   `inferred` or `not_stated`, a confidence and a verbatim quote. Validators then normalise:
   units (`normalize_unit`; "tons" is ambiguous and does not fill the quantity), Incoterm codes,
   ISO countries and currencies, date order. A stated field whose quote is not found in the text
   has its confidence halved and carries `evidence_not_found`.
2. **Gaps** are the quote-critical fields (product, quantity, packing, Incoterm, delivery window,
   payment terms, destination) that are not stated, unusable, or below 0.5 confidence. Gaps are
   always surfaced on the panel and become a clarifying question built from a template and
   proposed through Approvals (dedupe per requirement and gap set).
3. **Filling the requirement**: only blank columns are filled (person-entered values always win),
   through `RequirementService.update` (version check, audit). Per-field analysis with evidence is
   written to `requirements.analysis`; a missing line is created from the extraction; a single
   unmatched line gets the matched product.
4. **Catalogue match**: exact first (SKU in the text, or the catalogue name equal to / contained in
   the request), then dense search in the `products` collection with a cosine floor of 0.70
   (a prior, to be calibrated on the RFQ golden set); alternatives are listed.
5. **Documents and compliance** come from `RulePackService.preview` (starter packs until the
   workspace installs its own) using the destination, Incoterm, payment method, matched products'
   HS codes and categories — never from the model. Documents the buyer asked for that no rule
   requires are listed as notes.
6. **Credit and terms**: open exposure = confirmed, unclosed sales orders in the credit-limit
   currency (no FX guesses, ADR 0023 §7); deviations against master data and history: payment
   days ("60 days requested vs usual 45 days"), payment method, Incoterm, currency, credit limit.
7. **Quotation**: drafted once per requirement through `RequirementService.draft_quotation` (last
   prices to this buyer, current costs). It is proposed to the buyer only when every line has a
   price; otherwise it stays a draft with a note. Prices come from history, never from the
   message.
8. Source conversation held, no customer, or no contact: analysis is stored, nothing is proposed.

## Consequences

- The panel always shows what the buyer did not say.
- The analysis is re-runnable; re-runs keep the drafted quotation and the existing proposals.
- Freight estimates (BUILD_PROMPT §8.3 step 2) wait for the freight module (M9).
