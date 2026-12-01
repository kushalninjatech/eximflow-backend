# 0073 · Migrating shipments to status tracks, and the transition for clients

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0006 (migrations), 0065 (OpenAPI contract), 0071

## Decision

1. **Migration 0040** (revision `0040`, down `0043` after the Build 1 re-chain) maps every
   shipment's stage (for one on hold, the stage it left) onto the tracks, conservatively —
   under-stating is safe because the coordinator derives forward from the facts on the next
   proposal, over-stating is not:

   | stage | ops | documents | regulatory |
   |---|---|---|---|
   | planning | planning | not_started | not_started |
   | booking | booked if the current booking is confirmed, else planning | not_started | not_started |
   | docs | booked | in_progress | not_started |
   | customs | booked | in_progress | filed |
   | at_sea | sailed | in_progress | export: cleared; import: cleared if IMPORT_CLEARED is recorded, else filed |
   | arrived | arrived | in_progress | as at_sea |
   | payment | arrived | released | as at_sea |
   | closed | delivered | released | complete |
   | cancelled | as booking | not_started | not_started |

   `money` comes from the shipment's invoices and realisation records (not cancelled: none →
   not_invoiced, all paid → paid, or realised when the pack realises and every record is complete;
   some settled → partly_paid; else invoiced). `status` is on_hold / closed / cancelled for those
   stages, else open; every `*_since` is the old `stage_changed_at` (else `created_at`); `phase` is
   computed with the same rules as `phase_of` (a test checks they agree row by row).
   `realisation_required` comes from each tenant's country pack as of this revision. No history
   rows are invented for the migration.
2. **Closed shipments keep `closed`** even where the new rule (all four tracks complete) would not
   hold for them (e.g. closed without payment under the old machine). They are terminal; the rule
   applies to every close from now on.
3. **Saved views and view preferences** of the shipments page: `group_by = stage` becomes `phase`,
   a `stage` filter becomes the matching `phase` filter (booking / docs / customs → pre_shipment,
   at_sea → in_transit, arrived / payment → post_shipment). Other pages (orders call their status
   "stage") are untouched.
4. **Downgrade** restores `stage` / `previous_stage` from the tracks with `legacy_stage` (a
   planning shipment with a current booking was in `booking`), drops the new columns and the
   history table, and maps saved views back (phase → stage, track groupings → stage, track filters
   dropped). Round-tripping old data gives the same stages (tested).
5. **Backfills run with FORCE RLS switched off** for the tables they touch, inside the migration's
   transaction, as migration 0020 does.
6. **Client transition (breaking, one release of overlap):**
   - `POST /shipments/{id}/transitions` needs `track`; `{to: "at_sea"}` is a 422.
   - `?stage=` and `group_by=stage` are gone (422); use `phase` or a track.
   - `stage_label`, `allowed_transitions`, `previous_stage`, `stage_changed_at` are gone; use
     `phase_label`, `transitions[]`, `status`, `tracks.*.since`.
   - `stage` stays on shipment responses, read-only and marked deprecated, computed from the
     tracks; it is removed in the next release.
   - Domain event `shipment.stage_changed` is replaced by `shipment.track_changed`,
     `shipment.status_changed` and `track_changes` on other shipment events.
   - Purser: `search_shipments.phases` replaces `stages`; metric `shipments_by_phase` replaces
     `shipments_by_stage`. Tracking reports moves as `"<track>:<state>"`.

## Consequences

- Branches built in parallel that still read `Shipment.stage` or send `TransitionRequested(to=…)`
  fail type checks after the merge; they move to the tracks (`status` for "is it closed",
  `ops_state` for "has it sailed", `TracksRefreshRequested` to report facts).

## Amendment (2026-12-01, before merge)

- **The migration doesn't import the packs.** §1's "`realisation_required` from each tenant's
  country pack as of this revision" is a table frozen in the migration (`IN`: export, the only
  pack with a realisation scheme today), so re-running 0040 later gives the same result whatever
  the packs say by then. The coordinator re-reads the pack on every proposal (ADR 0072 §6), so a
  pack that starts realising later reaches existing shipments on their next change, without a
  migration.
- **Load tests write tracks.** `loadtests/generate.py` inserts open shipments with the four track
  states and the computed phase (it inserted `stage`), and the board scenario groups by `phase`.
