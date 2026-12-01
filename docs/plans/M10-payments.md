# M10 · Payments: receivables, matching, collections, realisation, incentives

Scope of this branch (`feat/payments`): data model, deterministic matching and statement parsing,
collections (ageing, payment patterns, reminders through Approvals, due-date timers), realisation
and incentives through country packs, and the API. AI reading of bank-advice emails (FIRA/advice
→ payment lines) comes with the intake wave and feeds `POST /payments` with `source=advice_email`.

- Tables (migration 0021, down 0015, forced RLS): `invoices`, `payments_received`,
  `payment_allocations`, `fx_rates`, `payment_settings`, `payment_reminders`,
  `realisation_records`, `incentive_claims`. Receivables/ageing are computed from
  `invoices.outstanding_amount` (no separate table; ADR 0043).
- Pure, test-first: `app/services/payments/{money,matching,statements,ageing,patterns,reminders}.py`.
- Packs: `CountryPack.realisation` (stages, deadline, filing draft builder) and
  `IncentiveProgram.rules` (blocker rules). IN declares FIRA → e-BRC and RoDTEP / drawback /
  IGST-refund blockers; other packs declare none (ADR 0045).
- API: `GET /payments/summary`, `GET/POST /invoices`, `GET /invoices/{id}`,
  `POST /invoices/{id}/reminders`, `GET/POST /payments`, `POST /payments/statements`,
  `GET /payments/{id}`, `GET /payments/{id}/suggestions`, `POST /payments/{id}/allocate`,
  `GET/PUT /payments/settings`, `GET /realisation`, `POST /realisation/{id}/stages`,
  `GET/POST /incentives`, `PATCH /incentives/{id}`, `GET/POST /fx-rates`.
- ADRs 0043 (receivables, matching, FX, auto-apply), 0044 (collections, visibility),
  0045 (realisation and incentives via packs).

Acceptance (M10: "matching handles partial payments and bank charges in tests; e-BRC and incentive
drafts never file automatically"): `tests/services/payments/test_matching.py` (matrix),
`tests/services/payments/test_statements.py`, `tests/integration/payments/*` (API flows, RLS,
permissions, reminders routed to Approvals, no government filing proposed).
