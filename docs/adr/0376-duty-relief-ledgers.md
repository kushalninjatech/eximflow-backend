# 0376 · Duty-relief authorisation ledgers

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0126 (relief programmes, `ReliefTerms`, the ledger hook), 0044 (amounts need
  `finance:read`), 0074 (archive, not delete), 0082 (unit conversions); hard rules 8 and 9
- Screens: LIC-01, LIC-02, LIC-03 · Build Map: BM-152 · API: `/licences`

## Context

Duty-relief schemes let a company import inputs or capital goods without duty against an
obligation to export: India's Advance Authorisation and EPCG, EU inward processing, Mexico's
IMMEX and the free-zone and bonded schemes other packs list. Missing the obligation means paying
the duty back with interest, so exporters keep each authorisation as a ledger: what may be
imported and what has been, what must be exported and what has been, and the due dates.
ADR 0126 prepared the pack half (`ProgrammeKind.RELIEF`, `ReliefTerms` with the claim fact that
holds the authorisation number) and the core hook (`ReliefLedger.entry_changed`, called by the
incentive service in the claim's transaction, answered by `NoReliefLedger` until now).

## Decision

1. **Pack-driven, global.** An authorisation names `pack_code` (default: the workspace's home
   pack, stored as the pack's own code, so `DE` is `EU`) and `programme_code`; the programme must
   exist in that pack with `kind=relief`, else 422 `programme_not_relief`. There is no India-only
   scheme enum: the read carries `programme_name` (and `authorisation_label`) from the pack.
2. **Tables** (migration 0466, forced RLS on all three):
   - `relief_authorisations`: number (the authority's, unique per tenant + pack + programme among
     live rows), issued on, import valid until, obligation due on, currency, `duty_saved` and
     `eo_required_value` NUMERIC(18,4), status (`active`, `obligation_fulfilled`,
     `closure_applied`, `closed`, `expired`), closing reference and date, notes, version, audit
     columns, `archived_at`.
   - `relief_authorisation_items` (import entitlements): line number, description, HS / national
     code, UN/ECE unit, allowed quantity (null for value-only schemes), allowed value.
   - `relief_authorisation_links`: kind `import` (debits an item) or `export` (discharges the
     obligation), source `manual` / `claim` / `declaration`, the claim or customs declaration it
     came from, document reference, date and line, item, quantity + unit, value in the
     authorisation's currency. One link per claim per authorisation (partial unique index).
3. **Usage is derived, in SQL.** An item's `used_quantity` / `used_value` are the sums of its
   import links; `eo_fulfilled_value` is the sum of export links. Nothing is typed.
4. **Units.** An import link's quantity is converted to the item's unit with the reference SI
   factors (`UnitConverter`, ADR 0082) and stored in that unit (the entered quantity is kept in
   the audit entry); a unit of another kind is 422 `unit_not_convertible`, an unknown code 422
   `unit_unknown`. Imports must name an item of the licence (`link_item_required`,
   `link_item_unknown`); exports never do (`link_item_export`).
5. **Over-use is accepted and flagged.** Customs already let the goods in, so a link past an
   item's allowed quantity or value is stored; the item and the licence carry
   `warnings: ["over_entitlement"]`. Other warnings: `claim_value_missing` (a claim link without a
   value in the licence's currency) and `link_item_missing` (an import claim link, which can't
   name an item).
6. **The ledger hook** (`AuthorisationLedger`, `app/services/relief_ledger.py`) replaces
   `NoReliefLedger` where the API assembles the incentive service, on the request's session (same
   transaction). For each relief claim it keeps at most one `source=claim` link:
   - on the live authorisation of the claim's pack and programme whose number equals the claim's
     authorisation fact (`ReliefTerms.authorisation_fact`, default `authorisation_ref`);
   - only once the claim has its declaration number and date, and not while it is `rejected`
     (a rejected or renumbered claim's link is removed; a claim that names another number moves);
   - kind from the programme's direction (import-side reliefs debit, export-side discharge),
     document = the claim's declaration, line 0 (the whole declaration), value = the linked
     customs declaration's value, else the claim's issued invoice total, when in the licence's
     currency; otherwise 0 and flagged.
   - A claim recorded before its authorisation is picked up when the authorisation is created
     (`rescan` in the create path). Claims naming no live authorisation are ignored.
   Each change bumps the licence's version and writes an audit entry and an event.
7. **Writes** (`finance:write`): create (`Idempotency-Key`), `PATCH` (`If-Match`: dates, values,
   notes; `items` replaces the list only while no link names an item, else 409
   `licence_items_in_use`), `DELETE` archives only a licence with no links (409
   `licence_in_use`), links are added with `If-Match` on the licence (duplicate kind + document +
   line: 409 `licence_link_duplicate`) and only manual links are deleted (409 `link_from_claim`).
   A `closed` licence refuses writes with 409 `licence_closed`, checked before the version.
8. **Reads** need `trade:read` or `finance:read`; values (duty saved, obligation, fulfilled,
   allowed and used values, link values) are null with `amounts_visible: false` without
   `finance:read`. Quantities stay visible. Events carry no amounts.

## Consequences

- Any pack's relief programme gets a ledger with no core change: adding `ReliefTerms` to a
  programme only improves the label and the claim fact.
- Statuses other than `active` are set by the amendment below (#306): timers, the closing
  workflow and linking from EximFlow customs declarations.
- The customs-refresh path (`app/services/customs_links.py`) builds its own incentive service
  with `NoReliefLedger`; a claim changed only by a customs refresh updates its link at its next
  write through the API. Wiring the ledger there is a follow-up.

## Amendment (#306): obligations, closing and declaration links

1. **Timers** (subject `licence`, keys `licence:<id>:<kind>:<n>`, local midnight in the
   workspace's zone, handlers idempotent, re-armed when dates change, cancelled when no longer
   called for): `licence_import_validity` 30 and 7 days before `import_valid_until`;
   `licence_obligation_due` 90, 30 and 7 days before `eo_due_on` while the licence is `active`
   with value still open; `licence_closing_due` before the closing date when a pack states it as a
   parameter (`ReliefTerms.closing` is prose today, so `closing_due_on` is null and nothing is
   armed). A reminder creates one task for finance (assignee none, record the licence) and one
   `expiry_reminder` notification per finance member. Reminders go to people in the workspace
   only. No new notification kind and no migration.
2. **Status.** `active` becomes `obligation_fulfilled` when the export links' value reaches
   `eo_required_value` and goes back when a link is removed or the required value rises (also
   after a PATCH). Fulfilling cancels the obligation timers. `POST /licences/{id}/transitions`
   `{to, reference, on}` records `closure_applied` (from `active`, `obligation_fulfilled` or
   `expired`) and then `closed` (only after the application): else 409 `invalid_transition`. The
   reference and date are stored in `eodc_ref` / `closed_on` (the later one replaces the earlier;
   the audit trail keeps both). Both cancel every timer. `closed` still refuses edits.
3. **Expiry.** A timer the day after `import_valid_until` and one the day after `eo_due_on` check
   the licence: still `active`, both dates behind it, value still open: it becomes `expired` with
   an event, a task and a notification. A PATCH that moves a date ahead reopens an `expired`
   licence to `active`.
4. **Declaration links.** `POST /licences/{id}/links/from-declaration` takes a filed, cleared or
   completed customs declaration of the workspace (`draft` and `cancelled` are 422
   `declaration_not_final`) in the licence's currency (else 422 `link_currency_mismatch`; never
   converted) and creates one `source=declaration` link per line (all lines, or `line_nos`) with
   the line's value; an export declaration discharges, an import declaration debits `item_id`
   (required). A line without value is 422. Declaration links, like manual ones, can be removed.
5. **Calendar.** The read carries `closing_due_on` and `next_due {kind, on}`: the nearest open
   date (import validity until it passes; the obligation while `active`, overdue included).
6. **Events:** `licence.obligation_fulfilled`, `closure_applied`, `closed`, `expired`, and
   `licence.date_due` for a reminder.
