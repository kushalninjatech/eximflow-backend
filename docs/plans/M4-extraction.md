# M4/M5 · Document reading and Document check (ExtractionGraph, CheckGraph, evals)

Branch `feat/extraction`. Builds on documents (ADRs 0029-0031), rules and checks (0032-0034),
approvals (0026) and the AI core (0013-0016). Decisions: ADRs 0046-0048.

## Scope

| Piece | Where |
|---|---|
| OCR port (Tesseract, fake, factory) | `app/clients/ocr/` |
| Readers, schemas, prompts, routing | `app/ai/readers/documents.py`, `app/ai/schemas/document_extraction.py`, `app/ai/prompts/{document_type,document_fields*,name_equivalence}/v1.md`, `tasks.yaml` |
| Type features, validation, registry | `app/ai/extraction/` |
| State machine, ExtractionGraph, CheckGraph | `app/ai/graphs/` |
| Runs, thresholds, AI analysis (migration 0022) | `app/models/extraction.py`, `app/repositories/extraction.py` |
| Services | `app/services/extraction_service.py`, `check_workflow_service.py`, `check_matrix.py` |
| API | `app/api/v1/endpoints/extraction.py` |
| Workers | `app/workers/extraction.py`; render → reading hook in `app/workers/documents.py` |
| Evals | `evals/synth`, `evals/suites/{extraction,check}` |

## Endpoints

- `POST /api/v1/documents/{id}/extract`: 202, queues a reading (`documents:write`).
- `GET /api/v1/documents/{id}/extraction`: the latest run with per-field signals (`trade:read`;
  bank accounts are masked without `finance:read`).
- `GET /api/v1/extraction/thresholds`, `PUT|DELETE /api/v1/extraction/thresholds/{field_key}`
  (`If-Match` on update) and `POST /api/v1/extraction/thresholds/calibrate`: all need
  `settings:manage`.
- `POST /api/v1/shipments/{id}/check`: runs the CheckGraph now (`trade:write`).

## Flow

1. Upload.
2. Render (`ingest` queue).
3. `ExtractionRunner` (`ai_heavy`): `ExtractionGraph` → `write_extracted`.
4. `eximflow.checks.run_shipment` (`ai_fast`): `CheckGraph` → `CheckService.run` → AI analysis of
   name, address and description findings → `request_amendment` proposals to the booking's
   forwarder.

## Acceptance evidence

- Every graph node is tested in isolation with the fake provider
  (`tests/ai/test_extraction_graph.py`, 44 tests). The cases cover:
  - malformed output, validation retry and fallback to another family;
  - `needs_review` and `deferred` runs;
  - evidence never invented, and partial-word matches not counted;
  - second opinion: agreement, disagreement, a field missing from the second reading, and the
    same-family guard;
  - threshold logic;
  - prompt injection staying inside the data block and changing nothing;
  - extra keys rejected;
  - type features, the decide reader, unsure and unknown types, and type conflicts;
  - OCR and vision reading;
  - payment-advice redaction rules.
- The CheckGraph has 12 tests (`tests/ai/test_check_graph.py`). AI analysis never changes a
  finding. Recipients come from master data even when a document value carries an injection.
  Proposals carry a dedupe key, and internal or unrecipiented documents are skipped.
- The golden set gives 100% recall on blocking injections and 0% false positives
  (`tests/evals/test_eval_suites_fast.py`). This holds both on ground truth and on values read by
  the ExtractionGraph.
- End to end on real Postgres and RustFS (`tests/integration/extraction/test_extraction_e2e.py`):
  1. Synthetic CI, PL and BL draft are uploaded.
  2. They are rendered.
  3. They are read; every field is boxed and needs review.
  4. `ai_runs` and `llm_calls` are recorded.
  5. The check is queued.
  6. `POST /shipments/{id}/check` finds the HS code on the BL draft.
  7. The correction request lands in Approvals for the forwarder, and a re-run doesn't duplicate
     it.
- RLS isolation and migration parity for the 3 new tables
  (`tests/integration/extraction/test_extraction_rls.py`).
- Real-model evals: `uv run pytest evals -m eval` (needs keys for two families; writes
  `.scratch/evals/*.json`).

## Demo script

```bash
make up && make migrate && make run && make worker
# upload a synthetic BL draft for a shipment with a booking + forwarder contact:
uv run python -m evals.synth.generate --out .scratch/golden --shipments 2
curl -F file=@.scratch/golden/shipment-00007/BL_DRAFT.pdf -F document_type_code=BL_DRAFT \
     -F shipment_id=$SHIPMENT -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/documents
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/documents/$DOC/extraction
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/shipments/$SHIPMENT/check
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/approvals
```

## Open items

- Weekly recalibration from `field_corrections` (ADR 0048).
- Issuer parties for certificates, so their corrections can be drafted (ADR 0047).
- Measure the M3 coverage targets with real models once keys exist.
