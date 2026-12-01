# 0105 · Effective-dated country-pack parameters, destination packs, and the post-shipment close guard

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0012 (pack framework), 0045 (realisation), 0071–0073 (tracks and their facts)

## Decision

### Parameters with effective dates

1. A pack carries `parameters` (key, label, value, unit, effective from/to, what it applies to,
   sources, an optional "still to verify" note) and its realisation scheme carries `periods`
   (`RealisationPeriod`: months, effective window, an optional currency, the basis in words,
   source). The deadline of a realisation record is the period in force on the invoice date for
   the invoice's currency (a currency-specific period wins), else the scheme's default.
2. **India** (RBI, verified 2026-12-01 against rbi.org.in): 9 months until 13-11-2025 (FEMA
   23(R)/2015-RB, Reg 9); 15 months from 14-11-2025 (FEMA 23(R)/(7)/2025-RB); 9 months from
   05-06-2026 (FEMA 23(R)/(8)/2026-RB); from 01-10-2026 the Foreign Exchange Management (Export and
   Import of Goods and Services) Regulations 2026 (FEMA 23(R)/2026-RB, as amended by
   FEMA 23(R)/(1)/2026-RB before commencement): 9 months from the date of shipment, 12 months when
   invoiced or settled in INR. The period is counted from the invoice date, the earliest of the
   candidate dates, so the deadline shown is never later than the legal one.
   `TODO(verify)`: what "date of shipment" means (LEO, shipping bill or sailing date), and whether
   exports made between 14-11-2025 and 04-06-2026 keep 15 months (no saving clause found).
   Parameters also list the goods purpose codes DGFT accepts for e-BRCs.
3. **`GET /country-packs`** lists the deep packs with `home` (the workspace's country, always on)
   and `enabled`; **`GET /country-packs/{code}`** returns a pack's parameters, realisation scheme
   (stages, periods, certificate), remittance scheme, incentive programmes, declarations, tax ids,
   registrations, notes and sources. Any member reads them (SET-11).
4. **`PUT /workspace/country-packs {codes}`** (owners and admins) replaces the destination packs a
   workspace enables (`workspace_country_packs`, RLS). Codes must resolve to a deep pack (EU member
   states resolve to the EU pack and are stored as given); the home pack is implicit. Audited, event
   `workspace.country_packs_changed`. Which rules read the enabled packs is the rule engine's
   business; this stores the choice.

### Closing a shipment after realisation (C6 exit)

5. The rule stays where ADR 0071 put it: a shipment closes only when all four tracks are complete,
   and for a realisation-required export money is complete at `realised` (every invoice paid and
   every realisation record at its certificate stage) while regulatory is complete only when money
   is realised and no incentive claim is open. This ADR tightens the facts and the refusal:
   - drafts and cancelled invoices don't count as invoiced; a `credited` invoice counts as settled;
     a cancelled realisation record (its allocation was undone) doesn't count;
   - an incentive claim moves to `received` only with its credited amount (422
     `credit_amount_required`), so "credit recorded" means an amount was recorded;
   - when closing is refused, `missing` lists, after the incomplete tracks, the post-shipment
     obligations still open: `invoices_paid`, `realisation` (no realisation recorded yet),
     `realisation_certificate` (a record still waits for its certificate, the e-BRC in India) and
     `incentive_claims` (a claim not yet credited or closed), each with a label in the message.
   The coordinator gathers the facts under the row lock as before (ADR 0072); no module writes a
   track.

## Consequences

- The close dialog says what to do next ("record the e-BRC", "record the RoDTEP credit") instead
  of only "Money complete".
- Packs gain data, not code paths: a country with a realisation rule adds periods and, if it has
  one, a certificate format.
