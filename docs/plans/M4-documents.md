# M4 (documents module) · Storage, rendering, canonical fields, evidence, review API

Scope of this branch (`feat/documents`); the AI extraction graph comes in a later wave.

| Area | Delivered |
|---|---|
| Tables (migration 0013) | `document_types`, `canonical_fields` (global, seeded, read-only); `documents`, `document_pages`, `document_fields`, `field_evidence`, `field_corrections` (tenant, forced RLS) |
| Storage | content-addressed uploads, versions per subject + type, size/type limits, virus-scan hook, signed downloads (ADR 0030) |
| Rendering | pypdfium2 + Pillow behind `DocumentRenderer`; Celery task on `ingest`; pages cached by file hash (ADR 0029) |
| Fields | deterministic normalisers, evidence matcher, status rules, `write_extracted` for the extraction workflow (ADR 0031) |
| API | upload, list, get, download, page image, re-render, fields, correct, confirm, type catalogue, field registry |

## Demo

1. `make up && make migrate && make run` and `make worker`.
2. Upload a synthetic BL draft: `curl -F file=@bl.pdf -F document_type_code=BL_DRAFT -F shipment_id=<uuid> -H "Authorization: Bearer ..." localhost:8000/api/v1/documents`.
3. `GET /api/v1/documents/<id>` until `render_status` is `ready`; open `pages[0].image_url`.
4. The extraction workflow (next wave) calls `DocumentFieldService.write_extracted`; then
   `GET /documents/<id>/fields`, `PATCH /documents/<id>/fields/consignee.text` with `If-Match`.

## Open items

- OCR port for scans (no word boxes until then); re-queue sweep for documents stuck in `pending`;
  calibration thresholds (all AI fields need review until they exist); foreign keys to shipments
  and orders after those modules merge; moving `field_corrections` into the general `feedback`.
