# 0352 · Dangerous goods declaration: a record of what a person adds to the products' DG data

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0052 (documents from master data), 0095 (finalise and revise), 0124 (document labels)
- Screens: SHP-20 · Ticket: #220

## Context

Chemical and pharma exporters hand the carrier a Dangerous Goods Declaration (DGD, IMDG Code 5.4.1)
and a container packing certificate (5.4.2). The DG data of each product (UN number, proper
shipping name, class, packing group, flash point, EmS, marine pollutant) already lives on the
product, and the document engine drafted a `DGD` from it. The declaration's own fields (the
24-hour emergency contact, who signs and where, n.o.s. technical names, limited quantity, net
quantity of dangerous goods per line, the packer) had nowhere to live, so the DGD was incomplete.

## Decision

1. **One declaration per shipment** (`dg_declarations`, `shipment_id` unique, forced RLS,
   versioned), created as a `draft` on the first `GET /shipments/{id}/dg-declaration`. Its lines
   are the shipment's lines whose live product is DG and has DG data; each line lists the live
   containers whose contents hold it. A shipment with no such line answers 409 `no_dg_lines` (GET
   and PUT).
2. **Product DG data is never copied.** Every read, and every DGD, takes it fresh from the
   product, so a correction to the product shows up at once. The declaration stores only what a
   person adds: the header fields and, per shipment line id (`line_details` JSONB), the technical
   name, limited quantity, net quantity and its unit (a Rec 20 code of a mass or a volume; a
   quantity always has its unit, else 422 `dg_line_invalid`).
3. **Complete** means: emergency contact name and telephone, signatory name and place of signing,
   and a technical name on every line whose proper shipping name contains "N.O.S." (case
   insensitive). `missing` lists what is not there yet (`lines.<line_no>.technical_name` for
   lines). The compose loader refuses a DGD for an incomplete (or never opened) declaration with
   409 `dg_declaration_incomplete {missing}`; the preview refuses it too. Nothing is defaulted: the
   company's default signatory is not copied in, because the person signing a DGD must be trained
   for it.
4. **The DGD prints the declaration** (`DgDeclarationSnap` on the master snapshot): the technical
   name in brackets after the proper shipping name, limited quantity, net quantity and the
   containers per line, the emergency contact, additional information, the container/vehicle
   packing certificate with the packer's name, and the signatory, position, place and the
   document's date. A snapshot without a declaration (every other document; the sample data)
   prints exactly as before.
5. **Final and revise.** A DGD generated from the complete declaration marks it `final` with
   `document_id`, `generated_document_id`, `doc_number`, `finalized_at` and `signed_at` (the time
   the declaration was made final), and bumps its version (an append-only hook after the document
   is stored, in both the new-document and the same-bytes paths of `ComposeService.generate`). The
   loader locks the declaration row and records its version; the hook marks it final only if that
   version is still current, so the declaration called final is the one printed. A `PUT` on a
   final declaration needs `revision_reason` (at least 5 characters, else 422
   `revision_reason_required`, checked before the version) and returns it to `draft` (clearing
   `finalized_at` and `signed_at`, keeping the last document's ids); the next DGD is a new
   version of the same document lineage (ADR 0095 §6).
6. **Writes**: `If-Match` required; header fields are trimmed, a blank text clears; lines are
   named by `line_id` (an unknown or non-DG line is 422 `dg_line_unknown`); a PUT that changes
   nothing on a draft does not bump the version. Every change is audited on the shipment
   (field-level changes, the reason when reopening) and emits `shipment.dg_declaration_updated`.
   GET needs `trade:read`, PUT `trade:write`.
7. Digital signing of the DGD is out of scope (a later ticket); `approval_id` is reserved (null).

## Consequences

- An existing flow that generated a DGD straight from product data (no declaration) now gets 409
  `dg_declaration_incomplete` until someone fills the declaration in.
- The IMDG paragraph on n.o.s. technical names and the packing certificate wording are marked
  for verification (register entries `GLOBAL-IMDG-NOS-TECHNICAL-NAME`,
  `GLOBAL-IMDG-PACKING-CERTIFICATE-WORDING`).
