# 0098 · Customs: broker jobs, checklist review, declarations validated by country packs

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0003 (customs declarations are generic, packs own the specifics), ADR 0012 (pack
  shape), ADR 0072 §5 (customs facts feed the regulatory track; see ADR 0101)
- Screens: CUS-01…05 (API_PLAN §8)

## Context

Exporters hand the customs filing to a broker (India: the CHA). The broker sends a draft
("checklist") of the declaration; the exporter checks it against the invoice and packing list,
returns it with corrections or approves it; the broker files; customs releases the goods (India:
Let Export Order) and the carrier files the manifest (India: EGM). Today the regulatory track is
moved by hand or by a CUSTOMS_CLEARED milestone, and nothing records the declaration itself.
Hard rule 9: nothing jurisdiction-specific in the core, and we never file anything.

## Decision

1. **Customs job, one per shipment** (`customs_jobs`, `GET/PUT /shipments/{id}/customs-job`): the
   broker (a party with the `customs_broker` role), the broker's job reference, documents sent to
   the broker (document id, date, channel, note) and the broker's charges (`customs_job_charges`,
   exact money per currency). It is a singleton sub-resource: `GET` returns an empty job with
   version 0 until the first `PUT`, which sends `If-Match: W/"0"` (as approval limits do). Its
   history is recorded on the shipment (`subject_type = shipment`), where the panel lives.
2. **Checklist versions are documents** (`customs_checklists`). `POST …/customs-job/checklists`
   takes a file (stored by `DocumentService` as type `CUSTOMS_CHECKLIST` on the shipment, a new
   version of the previous checklist's document) or the id of a document already stored (an
   attachment saved from an email). Version numbers count per job. A new version supersedes a
   pending one. `POST …/checklists/{version_no}/decision {decision: approve | return,
   corrections[], note}` decides the latest version only (409 `checklist_not_latest`), once
   (409 `checklist_decided`); a return needs at least one correction `{field, found, expected,
   note}`. The broker is told by a person through the composer (`POST /messages`, C3); nothing is
   sent from here.
3. **Declarations are a generic record** (`customs_declarations` + `customs_declaration_lines` +
   `customs_declaration_events`): shipment, country (whose pack validates; export defaults to the
   shipment's origin, import to its destination, else the workspace's country), declaration type
   (a pack's `DeclarationType`, matching the shipment's trade direction), number and date, customs
   office, value basis, value in the invoice currency, exchange rate and value in the customs
   currency (the pack's currency), lines (description, tariff code, quantity + unit, value) and
   `data`/line `data` for the pack's own fields. Status: `draft` (no number yet) → `filed` (number
   and date) → `cleared` → `completed`, or `cancelled` through `POST …/transitions {to: cancelled,
   reason}`. A cleared declaration keeps its number, date and type (409 `declaration_cleared`);
   values and lines can still be corrected (post-clearance amendments are recorded as events).
4. **Packs declare the schema** (`app/packs/customs.py`): per declaration type its header and line
   fields (`FieldSpec`: key, label, kind text/bool/date/decimal/choice, required, choices,
   pattern), the shapes of the number and the customs office, the value basis, the tolerance
   between `value × rate` and the customs-currency value, cross-field rules (pure functions
   returning issues) and the event kinds with their generic effect (`cleared`, `exited`,
   `amended`). Unknown keys in `data` are refused. Errors are 422 `declaration_invalid` listing
   every issue (`issues: [{field, code, message}]`); warnings (e.g. an unusual number length) are
   returned on the record, never block. `GET /customs-declaration-types?country=&direction=`
   serves the schema to the form (CUS-04/06).
   - `_global`: one export and one import declaration, events `release` (cleared), `exit`
     (exited), `amendment`.
   - **IN**: shipping bill (header: SB type, IGST status LUT / bond / IGST paid with the LUT ARN or
     IGST amount, AD code, port code shape `IN` + 4; lines: scheme code, RoDTEP, drawback with
     serial number, licence type and number) and bill of entry (header only, duties are P1);
     events `leo` and `egm` (export), `ooc` (import), `amendment`. Shapes and code lists that could
     not be checked against a primary source are marked `TODO(verify)`.
5. **Events** (`POST …/events {kind, date, ref, note}`) are append-only. They need a filed
   declaration and a date not before the declaration's nor in the future; `exited` needs a
   `cleared` event first; a second `cleared` or `exited` is 409. The declaration keeps
   `cleared_on`, `exited_on` and `exit_ref` for the register (CUS-01). A cancelled declaration
   takes no events.
6. **Records.** A declaration is a record subject (`customs_declaration`: read `trade:read`, write
   `trade:write`), so it carries files, comments, tasks and history; its number is found by
   lookup and search. Every write has an audit entry and a domain event
   (`customs_declaration.created|updated|event_recorded|cancelled`, `customs_job.updated`,
   `customs_checklist.added|approved|returned`).

## Consequences

- Other countries' declarations (EEI/ITN, MRN, pedimento) are pack data, not migrations: a pack adds
  a `DeclarationType` with its schema.
- Incentive claims still carry the declaration reference as text (ADR 0045); the money module can
  read the shipment's declarations and their line flags instead (seam:
  `CustomsDeclarationRepository.for_shipment`).
