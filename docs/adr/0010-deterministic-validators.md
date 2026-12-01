# 0010 · Deterministic validators: placement and result model

- Status: accepted
- Date: 2026-12-01
- Amends: BUILD_PROMPT §9.2 (`ai/validators`)

## Context

§9.2 places validators under `ai/validators`. They are used by much more than AI: master-data
services (tax ids, IBANs), document check rules, the rule-pack engine and the country packs.
Putting them under `app.ai` would make packs and services depend on the AI package.

## Decision

1. Validators live in **`app/validators/`**: pure functions with no database, network, web
   framework or vendor SDK. Two import-linter contracts enforce it ("Validators and packs are
   pure", "Validators are jurisdiction-free": validators never import `app.packs`; packs build on
   validators).
2. Every validator returns **`Result[T]`** (`app/validators/result.py`): the normalised value plus
   a tuple of `Issue(code, severity, message, params)`. `ok` is false only when there is an
   ERROR; WARNINGs (e.g. "test BIC", "chapter looks implausible", "unofficial check digit
   failed") never block. Validators don't raise for bad *input*; they raise `TypeError` for
   programming errors (floats where `Decimal` is required, naive datetimes).
3. Codes are a `StrEnum` (`ValidationCode`, stable, machine-readable); the English text is in
   `app.core.copy.VALIDATION_MESSAGES` keyed by code value, so wording is reviewable and
   i18n-ready. A test enforces one message per code, placeholders that render, and no "agent".
4. Static reference tables (ISO 3166-1, ISO 4217 with minor units, SWIFT IBAN Registry) are
   generated into `app/validators/data/` by `scripts/gen_reference_tables.py` from published
   datasets; they are code, not runtime downloads.
5. Existence checks that need reference data (UN/LOCODE, IMDG Dangerous Goods List) take an
   injectable lookup (`LocodeLookup`/`AsyncLocodeLookup`, `DgTable` protocols). The built-in
   `SAMPLE_DG_TABLE` is illustrative only.
6. Severity choices that favour real traders over typo-catching:
   - ISO 6346 check digit 10 (folded to 0) is accepted with a warning.
   - Freight/insurance on an invoice whose Incoterm excludes them is a warning.
   - HS chapter–product plausibility is a warning.
   - "ton"/"gallon" are refused as ambiguous rather than guessed.

## Consequences

Services and the AI layer call the same validators; the checker can show every issue at once
(`Result.issues`) instead of the first failure. `TransportMode` lives in
`app/validators/incoterms.py` for now and can move to `app/core/constants.py` when shipments need
it.
