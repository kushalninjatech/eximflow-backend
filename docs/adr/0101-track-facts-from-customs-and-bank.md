# 0101 · Status-track facts from customs declarations and bank submissions

- Status: accepted
- Date: 2026-12-01
- Implements: ADR 0072 §5; amends ADR 0071 §2 (evidence table)

## Decision

1. `TrackFactsRepository` gains two aggregate reads per shipment, used by the coordinator under the
   row lock: `customs` (a live declaration of the shipment's trade direction with a number and a
   date; one with a `cleared` event) and `bank` (documents lodged: a bill covering the shipment that
   is submitted, forwarded, accepted, settled or refused).
2. Evidence (pure machine, `tracks.py`):

   | track state | new evidence | existing evidence kept |
   |---|---|---|
   | regulatory `filed` | `customs:filed` | — (was manual only) |
   | regulatory `cleared` (and the requirement for it) | `customs:cleared` | CUSTOMS_CLEARED / IMPORT_CLEARED milestone |
   | documents `released` | `bank:lodged` | DOCS_TO_BANK milestone |

   The requirement codes shown to people don't change (`milestone:CUSTOMS_CLEARED` is still what is
   missing when neither fact exists), and the other guards hold: `filed` still needs the
   pre-shipment documents approved or waived, `released` the cargo sailed.
3. Producers signal `TracksRefreshRequested` (`TrackSignals.facts_changed`) in their own
   transaction: declaration created, number/date set, event recorded, cancelled; bill submitted,
   refused, cancelled; links to shipments changed. Derivation stays forward-only (ADR 0072 §4): a
   cancelled declaration doesn't move the track back by itself.
