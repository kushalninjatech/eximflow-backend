# 0353 · Shipping instructions draft: master data plus a person's corrections

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0096 (sending the SI), 0095 (changing document data by hand), 0124 (document labels)
- Screens: SHP-13 · Ticket: #233

## Context

The shipping instructions (SI) a forwarder turns into the bill of lading were drafted straight from
master data. People routinely correct the consignee wording, the notify parties, the B/L form,
originals and copies, where freight is payable and the LC clauses the B/L must carry, and those
corrections had nowhere to live.

## Decision

1. **One draft per shipment** (`shipping_instruction_drafts`, `shipment_id` unique, RLS,
   versioned), created on the first read. It stores only `edits`: the edited fields by name, the
   corrected value (or `null` for a cleared optional field). Cargo rows and containers are never
   edited here; they come from the shipment and the packing list.
2. **Reads merge.** `GET /shipments/{id}/shipping-instructions` returns master data with the edits
   laid over it, `edited_fields`, and `master_values` (what master data says for each edited field)
   so the screen can offer "reset to master data". Master data keeps showing through for every
   field nobody edited, so a later change to the shipment still reaches the SI.
3. **Writes.** `PUT` takes any subset of the 15 editable fields (anything else is a schema 422),
   needs `If-Match`, and normalises each value (CRLF to LF, trailing spaces, blank lines out of
   party blocks). A value equal to master data removes the edit. Content errors answer
   `422 si_field_invalid {field}`: required fields (shipper, consignee, transport document type)
   cannot be cleared; originals and copies are whole numbers from 0 to 9; lengths and single-line
   fields are checked. A PUT that changes nothing does not bump the version. A real change is
   audited with field-level `changes` and appends `shipment.si_updated`.
4. **Master values.** The party blocks, places and booking come from the compose loader's own
   shipment snapshot, so address formatting is never re-implemented. The transport document type
   defaults from the mode (BL, AWB, CMR, CIM); the freight terms derive from the incoterm as the
   SI template always did; shipping marks come from the packing list. B/L form, originals, copies,
   also-notify, freight payable at, LC clauses and special instructions have no master source
   (`null`).
5. **Status** is derived: `draft` (the current SI document was not drafted from this `version`),
   `drafted` (`drafted_version == version`), `sent` (drafted and the same document was sent). Any
   PUT bumps `version`, so it makes a drafted or sent draft `draft` again; generating a new SI
   document clears the earlier send; generating again with nothing changed returns the same
   document and keeps its sent state.
6. **The SI document prints the draft.** Generating `SI` applies the merged values: edited
   consignee, notify and places replace the snapshot's own; the rest travels in a new optional
   `MasterSnapshot.si`. The template prints a "B/L particulars" block (transport document type,
   B/L form, originals, copies, freight payable at, shipping marks, LC clauses, special
   instructions) and "Also notify" beside notify, each line only when its value is set. An edited
   `freight_terms` replaces the incoterm-derived freight row; an edited shipper replaces the
   seller block. An SI nobody edited renders byte for byte as before (the unit tests render the
   previous template and compare). Generation records `document_id`, `generated_document_id`,
   `doc_number` and `drafted_version`; sending the document the draft was drafted into records
   `sent_message_id` and `sent_at` (sending an older document leaves the draft alone).
7. **Checks.** Edited consignee and notify become the SI's snapshot values, so the document check
   compares the SI with what the person set, as it does for any hand-changed document data (ADR
   0095); the recipients of the send still come from master data only (hard rule 3).

## Consequences

- The label catalog gains `si.*` keys in English. The Arabic catalog holds only the documents it
  is offered for (CI, PI, PL) and has no `si` section, so SI keeps falling back to English there.
- No amounts, identities or LC terms are editable; the draft cannot change who receives the SI.
