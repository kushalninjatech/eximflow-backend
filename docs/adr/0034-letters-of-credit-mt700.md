# 0034 · Letters of credit from SWIFT MT700, amendments from MT707

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §1.3, §8.6, §10; schema_v0 §8

## Decision

1. `parse_mt700(text)` (pure, `app/rules/lc/mt700.py`) reads block 4 tags (with or without the
   SWIFT envelope), requires 20, 31D and 32B, types dates (YYMMDD), amounts (`Decimal`, comma
   decimal mark), 39A tolerances, 43P/43T terms and the 48 period (UCP 600 default 21 days), and
   keeps every tag verbatim in `tags`. Oddities become `warnings`, not failures.
2. 46A and 47A are split into clauses (`+`, `1.`, `1)`, `(1)`, `-`) and given best-effort
   structure: document type (earliest document name in the clause), originals/copies (ISBP 821
   "in duplicate" = 1 original + copies, "3/3", "full set"), issuer, BL consignee/notify/freight,
   insurance cover; 47A kinds (must show LC number, discrepancy fee, third-party documents,
   documents dated before issue, vessel age, quantity tolerance, language, not acceptable).
   Applicant-controlled ("soft") clauses are flagged `is_risky`. The raw clause is always stored.
3. Amendments (MT707) are stored **pending** with `{field: {from, to}}` computed against the LC;
   only a person's `accept` applies them (BUILD_PROMPT §10: accepting LC amendments is never
   automatic). `/REPALL/` on 45B/46B/47B replaces the text and re-parses clauses; `/ADD/` and
   `/DELETE/` are recorded as unsupported tags for a person to apply.
4. Links to shipments and orders are plain UUIDs (those tables belong to other modules).

## Consequences

- TODO(verify): the MT707 field list against the bank's current SWIFT standards release (31E vs
  31D for the new expiry, 32B/33B increase/decrease) before relying on amendments beyond expiry,
  amount, tolerance, shipment and presentation terms.
