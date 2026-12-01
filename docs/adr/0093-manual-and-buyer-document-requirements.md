# 0093 · Manual required documents and per-buyer document rules

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0032 (rule-pack engine), 0041 (required documents per shipment), 0074 (archive)

## Context

DOC-12 lets a person add a document the rules don't ask for, set an owner and a due date, and mark
documents not needed. PTY-03f/PTY-08 keep a buyer's own document requirements (originals and
copies, wording, legalisation, labelling) that must reach that buyer's shipment checklists.
Required documents come from the rule-pack engine only (hard rule 6).

## Decision

1. **Manual rows.** `POST /shipments/{id}/requirements {document_type_code, name?, level, stage,
   provider, owner, due}` adds a row with `added_manually` and `rules_source = manual`; a document
   already required is 409 `requirement_exists` (set its owner/due instead). Recomputation keeps
   manual rows required whatever the rules say; if the rules later ask for the same document, the
   rule's data takes over and it stays required after the rules drop it. "Not needed" stays the
   waiver (reason required).
2. `PATCH /shipments/{id}/requirements/{code} {owner_user_id, due_at, note}` works on every
   required document; name, level, stage and provider only on manual-only rows (422
   `requirement_rule_fields`). Owners are active members. Reads add `overdue` (due and not
   approved or waived); the shipment summary lists due dates among its deadlines.
3. **Buyer rules** (`party_document_requirements`, master data of the party: `master:write`,
   audited on the party, archived not deleted, `If-Match` on its own version, one live rule per
   document type): document type, level, stage, provider, lead time, originals, copies,
   legalisation (none, chamber of commerce, apostille, embassy, consulate, notary), wording,
   labelling, notes, optional rule-pack conditions (mode, payment method, Incoterm …), active.
4. **They are one more rule pack.** For a shipment, `RequirementSync` turns the customer's live,
   active rules into a `buyer` pack (global jurisdiction, priority 0 so the buyer's provider wins
   the merge; the engine's own rules decide level and stage merging). The engine stays pure and
   deterministic. The row keeps the matching rule's `buyer_instructions` (originals, copies,
   legalisation, wording, labelling) and the note reads them in one line. A stored rule whose
   conditions no longer validate is skipped, never fails the shipment.
5. **Changes reach open shipments at once.** Creating, changing or archiving a rule recomputes the
   checklist of the customer's open and on-hold shipments through the coordinator (each writes only
   when something changed); the response says how many changed. Closed shipments keep theirs.

## Consequences

- `rules_source` gains `manual` (migration 0052). Downgrade deletes manual-only rows.
- The rule-pack preview (`POST /required-documents/preview`) has no customer and shows packs only.
