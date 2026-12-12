# 0285 · Destination requirements: references, registrations and printed statements

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0032 (rule packs), 0041 (required documents per shipment), 0071 (status tracks),
  0002 (one writer of shipment state)
- Ticket: #128 (E06, BM-117, GLOBAL_PLAN §5.7) · Migration 0357
- Screens: SHP-03f (required documents of a shipment); the destination-requirements panel comes
  with a later frontend ticket

## Context

Rule packs computed only the **documents** a shipment needs. Entering many countries needs more:

- a **reference** someone must obtain and record before the goods move (EG ACID, NG Form M /
  PAAR, the EU EUDR due-diligence statement number, a US FDA prior-notice confirmation);
- a **registration** a party must hold (CN GACC overseas-manufacturer registration, US FDA food
  facility registration, a CBAM authorised declarant);
- a **statement** printed on a document (the AU / ISPM 15 packaging declaration on the invoice).

Some of them must stop the shipment from going further (no ACID, no export to Egypt), and many of
the facts behind them are still to be checked with a broker or the authority.

## Decision

1. **Rule kinds.** `RuleSpec` (app/rules/requirements.py) gains, all optional so every existing
   pack keeps working: `requirement_kind: document | reference | registration | statement =
   document`; `reference_label`, `reference_pattern` (a regular expression the whole value must
   match); `registration_type` (a code, upper case); `statement_text` and `statement_documents`
   (the document types that print it); `blocks_stage` (a `RequirementStage`); `effective_from` /
   `effective_to`; `status: verified | to_verify = to_verify` and `verify` (what is left to check).
   Validation: only document rules name a `document_type_code`, and they must; each kind needs its
   fields (label; registration type; text and documents) and refuses the others' fields; a
   `verified` rule needs a source citation with an `https://` link; `effective_to` can't precede
   `effective_from`; a reference pattern must compile and may not repeat a group that itself
   repeats (`(a+)+`, `(\d*)*`, `(x{2,})+`: a heuristic against catastrophic backtracking; values
   are at most 120 characters).

2. **Row key: derived codes.** A shipment's requirement rows stay keyed by `document_type_code`
   (no foreign key there, ADR 0041). The other kinds derive it: `REF_<LABEL>`,
   `REG_<REGISTRATION_TYPE>`, `STMT_<RULE_KEY>`, upper case, every non-alphanumeric character
   `_`, cut to 32 characters (`RuleSpec.row_code`). Rules asking for the same thing (the same
   label, case aside) merge like document rules do; two different things that become one code (two
   spellings of a label, two statement rule keys, a document code that another kind derives) are
   a pack validation error (`pack_problems`). When rules merge, the leading rule's fields are kept,
   `blocks_stage` is the earliest any of them names, and `fact_status` is `to_verify` while any of
   them is.

   **Limit: packs are validated one at a time.** A starter pack and a workspace pack (or two
   workspace packs) can still meet on one code without asking for the same thing. The engine
   resolves it when it computes (`_one_kind` in `required_documents`) and logs
   `requirement_code_collision` with the code and the rule keys: one row has one kind, a document
   rule's if any rule is one (a real document type is never turned into a reference or a
   registration), else the leading rule's; rules of another kind are left out of that row. The
   same kind spelled differently in two packs (`A-CID`, `A CID`) still merges, with the leading
   rule's label and pattern. Publishing doesn't check against the other installed packs, because
   they change independently; the log is how an author finds out.

3. **Effective dates.** The engine skips a rule not in force on `ShipmentFacts.on_date`. A
   shipment's facts take its ETD (else today); a preview without a date sees every rule. `etd`
   joins the facts that recompute the requirements.

4. **Storage (migration 0357).** `doc_requirement_rules` gains the columns of the kinds
   (`requirement_kind` with its CHECK, the text fields, `statement_documents jsonb`,
   `blocks_stage` with its CHECK, the two dates, `fact_status` / `fact_verify` for `status` /
   `verify`); `document_type_code` is nullable, with `CHECK (requirement_kind <> 'document' OR
   document_type_code IS NOT NULL)`. A rule stored before has no `fact_status` and reads back as
   `to_verify`. `shipment_doc_requirements` gains the same kind fields, copied from the leading
   rule at every recompute, and what a person records: `reference_value`, `reference_recorded_at`.
   The amendment named three shipment columns (`requirement_kind`, `reference_value`,
   `blocks_stage`); the others the ticket body listed are kept because the row has to answer
   without re-running the engine: the pattern when a reference is recorded, the statement and its
   documents when a document is drafted, the registration type when its status is read.

5. **Statuses per kind** (`live_status`):
   - reference: `received` once a value is recorded, else `missing`;
   - registration: `received` while the provider holds a live registration of that type today:
     our company registrations of the shipment's entity for `us` (type code), a KYC file of the
     shipment's party otherwise (its kind or title, compared as codes): `buyer` the customer,
     `supplier` the shipper (or, on an import, the customer), `forwarder` the forwarder, `broker`
     the customs broker; other providers have no party, so the requirement stays open until it is
     waived. Expired, not yet valid or archived registrations don't count;
   - statement: always `received` (it prints), listed for transparency;
   - a waiver closes any kind.
   They are not documents: they don't count towards the documents track, the docs → customs
   filing guard, the documents block of the shipment summary (`required`, `percent_complete`,
   `overdue`) or the operations dashboard's documents counts; they hold the shipment through
   `blocks_stage` instead. An open one with a due date is still listed among the shipment's next
   deadlines.

6. **The checkpoint guard.** A requirement with `blocks_stage` that is open (a document not
   approved or waived; another kind not received or waived) stops the shipment's checkpoint
   (`app.core.shipment_status.checkpoint`) from moving past that stage. In `ShipmentCoordinator`:
   - a person's move (`_transition`) that would take the checkpoint past it (and further than it
     already is) is refused: **409 `destination_requirement_open`** with the stage and the codes;
     moves that don't advance the checkpoint (a hold, money, a correction) pass;
   - derived moves (`_derive`) are **held back, never raised**: the facts are recorded (a customs
     milestone, a declaration), and the tracks go as far as they can without passing the stage
     (`hold_back`: the furthest shortened moves whose states still meet their requirements). Once
     the requirement is met the next write moves them on. A shipment already past the stage (the
     rule appeared later) is held where it is, not moved back.
   - **opening balances are exempt on purpose** (`OpeningBalanceRecorded`, ADR 0113). They come
     only from the opening import and record where a shipment already stood when the workspace
     started (sailed, cleared), not a move a person makes now; refusing them would fail import
     rows for shipments that are already past the stage in the real world. Derived moves after
     the import are held as above, at the checkpoint the balance set.

7. **Recording a reference.** `POST /shipments/{id}/requirements/{code}/reference` with
   `{"value": str}` (`trade:write`; `If-Match` takes the shipment's version, like the sibling
   waive/patch routes; the code is the derived `REF_…` code). A typed `ReferenceRecorded`
   proposal: 404 for an unknown code, 409 `requirement_not_reference` for another kind (checked
   before the version, so a retry with an old ETag still gets it), 422 `reference_invalid` for an
   empty value or one that doesn't match the pattern. The same value
   again changes nothing. Event `shipment.reference_recorded`.

8. **Statements print through compose.** The snapshot carries the shipment's required, not waived
   statement requirements; the view's `doc.statements` lists those for the document's type, and
   the built-in CI and PL templates print them.

## Consequences

- Packs for destination countries (#132, #133) can express all four kinds with their sources and
  what is left to verify; the requirements panel can show kind, reference, blocking stage and
  fact status from `GET /shipments/{id}/requirements`.
- Workspace templates print statements only once they add the `doc.statements` block.
- The transition options of the change-status dialog don't yet list a blocking requirement; the
  move is refused with its reason when tried.
- The pattern heuristic can refuse a safe pattern (`([0-9]{2,4})+`); authors write the bounded
  form instead.

## Amendment (#732, 2026-12-11)

§3 said a preview without a date sees every rule. It now reads: a preview without a date sees the
rules in force today in the workspace's time zone (`RulePackService.preview` resolves a missing
`on_date` with `tenant_today`, and the response echoes the date it used). The engine called
directly with no date (`required_documents(facts, packs)`) still sees every rule. The sales-order,
import purchase-order, requirement-analysis and missing-document follow-up callers pass their
planned date (latest ship date, cargo ready date, delivery window start, ETD); when a record has
none, the preview falls back to today.
