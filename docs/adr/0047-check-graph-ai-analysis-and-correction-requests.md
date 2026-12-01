# 0047 · CheckGraph: field matrix, AI analysis that never decides, correction requests

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §8.6, §16 M6; CLAUDE.md hard rules 2, 3, 5; ADRs 0026, 0031, 0033, 0034

## Decision

1. **Field matrix.** `app/services/check_matrix.py` builds the matrix the check engine reads
   (ADR 0033) from these sources:
   - `MASTER`: the shipment's consignee and notify text, shipper, ports, Incoterm and currency.
     From its lines: the first HS code, total gross and net weight converted to kg, and packages.
     From its containers: numbers and seals. From the first line's product: the DG UN number and
     class.
   - `BOOKING`: the current booking's number, vessel, voyage, ETD and ETA, and its containers'
     numbers and equipment counts.
   - Every **current** document of the shipment, under its type code, with `#2`, `#3` for repeats.
     A document uploaded as `OTHER` uses the type it was last read as.

   How a stored field becomes a matrix value:
   - A code, number, date or list uses its normalised form.
   - Money and quantities use their amount.
   - Multi-word text (names, addresses, descriptions) uses the value as printed, because the
     engine's own text normaliser compares legal forms and the stored form has already lost
     "B.V." against "B V".
   - Table rows roll up: container numbers and seals into lists, `equipment.type` into
     `{type: count}`.
2. **Unreviewed values are checked too.** Fields that still need review are included. Without
   calibration that is every AI value. Leaving them out would hide discrepancies while they wait,
   and a missed blocking discrepancy costs money, while a false alarm costs a click. Each matrix
   value carries `evidence_ref = field:<id> status:<status>`, so a person can see a finding rests
   on an unreviewed reading.
3. **Deterministic first.** `CheckService.run` decides every finding and its severity.
   - The model step runs only for **open findings on name, address or description fields**:
     consignee, notify, shipper, buyer, seller, carrier, the LC applicant and beneficiary,
     addresses, the goods description and 45A.
   - The `name_equivalence` reader gets the two printed values as untrusted data blocks, with the
     field kind as trusted context. It returns `equivalent`, an explanation and a confidence.
   - The answer is stored in `discrepancy_ai_reviews`, once per finding fingerprint, with the
     model, prompt version, run id and quoted values (hard rule 5). It is shown as "AI analysis".
   - **It never creates, clears or changes the severity of a finding.** So a model is never the
     only signal for a blocking finding: there is no path at all from a model to a finding. A
     reader failure leaves the finding exactly as it was.
4. **Correction requests.** Open blocking findings are grouped by the document they are on.
   - **Carrier documents** (BL draft, BL, sea waybill, air waybill, booking, arrival notice,
     delivery order): one `request_amendment` from `document_check` per document, proposed through
     `ApprovalService.propose`.
     - The recipient is the current booking's forwarder, else its carrier, and that party's
       primary contact: email first, WhatsApp otherwise.
     - The body is built from a template and the findings' suggested fixes, never written by a
       model, and the document is attached.
     - The untrusted values the request quotes go to the outbound scanner as `inbound_excerpts`.
     - The dedupe key is `document_check:<shipment>:<source>:<sha of fingerprints>`, so a re-run
       never proposes the same request twice.
   - **Our own documents** (PI, CI, PL, SI, VGM, DGD, NWPD, beneficiary certificate, draft) are
     reported as fixed in EximFlow; nothing is sent.
   - **Documents from other issuers** (certificates, insurance) have no issuer in master data yet,
     so the draft is skipped with a reason and left to a person.
   - A forwarder without a usable contact is also skipped, with a reason.
5. **Runs.** `POST /api/v1/shipments/{id}/check` runs the graph in the request, with short
   transactions and no request transaction held. The `eximflow.checks.run_shipment` task (queue
   `ai_fast`) runs it after a document's fields are written (trigger `document_received`).

## Consequences

- The M6 quality gate holds on the synthetic golden set built from rendered documents
  (`evals/suites/check`): 100% recall on blocking injections and 0% false positives over 36
  shipments × 3 seeds. It also holds when the values come out of the ExtractionGraph
  (`tests/evals/test_eval_suites_fast.py`).
- A name difference the model calls equivalent still blocks until a person dismisses it. The
  explanation makes that a one-click decision. Downgrading on the model's word would trade money
  safety for convenience, so it is not done.
- TODO: issuers of certificates and insurance documents need a master-data link (a party per
  document type on the shipment) before their corrections can be drafted.
