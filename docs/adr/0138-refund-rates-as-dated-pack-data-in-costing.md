# 0138 · Refund and incentive rates as dated pack data in costing

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0084 (pack tariff data), 0086 (cost sheets), 0045 (incentives via packs),
  0023 (rounding)
- Screens: QUO-03; Build Map row 151

## Context

ADR 0086 let a cost sheet carry export incentives at a rate the person typed. The country pack
already holds the notified rates per tariff code with their dates, caps, sources and a `verified`
flag (ADR 0084). Typing a rate that the pack knows invites stale or wrong figures; applying a
rate the pack itself marks unverified would put an unconfirmed government credit into a price
decision.

## Decision

1. **`source: pack`** on a cost sheet's (or the calculator's) incentive takes, for every line, the
   rate the workspace's country pack notifies for the line's national export code (the product's
   classification for the workspace's country, else its HS code; on the calculator a typed
   `tariff_code`) on `rates_on` (default today) for `destination_country` (default the buyer's
   country). `source: manual` (default) keeps the typed single rate.
2. **Pack data gained destinations.** An `IncentiveRate` may list the destination countries it is
   limited to or excludes; without a destination only unrestricted rates apply. Additive: existing
   pack data is unchanged.
3. **Per-line amounts.** The engine computes each line's incentive on its FOB line total, never
   above its cap (the cap converted to the line's unit by UN/ECE factors and to the sheet's
   currency with the sheet's rates), rounds each line once and sums the printed lines (ADR 0023).
4. **What is applied** — the read shows every line's rate with its source, matched prefix,
   effective dates, notified and adjusted figures, notes and `verified` flag, and a status:
   `applied`; `unverified` (shown, **not applied** until a person sends `confirm_unverified` for
   that programme — recorded in the quotation's history as
   `incentives.<CODE>.unverified_confirmed` with the lines); `no_code`; `no_rate`; `cap_unit` (a
   cap per a unit the line can't convert to — not applied, since the cap couldn't be enforced);
   `fx_missing` (no rate for the cap's currency — not applied, never a guessed rate).
5. `GET /orders/quotations/{id}/incentive-rates` previews the rates per line before saving.
   Incentives stay income beside the margin, never a price reduction (ADR 0086 §6).

## Consequences

- The pack is the single source of rates for costing and claims; when packs-close-out adds
  drawback and other countries' refund data, costing picks it up without code changes.
- Rates are as of a date; a sheet saved today keeps its snapshot (the result stores the rates
  used), and a later save re-reads the pack.
