# 0048 · OCR with Tesseract, auto-accept thresholds per field type, synthetic evals

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §8.2, §9.1, §9.3, §16 M3; CLAUDE.md hard rules 5, 10, 11; ADRs 0004,
  0029, 0031

## Decision

1. **OCR port** (`app/clients/ocr/`): `OcrEngine.recognize(image) -> OcrPage`. An `OcrPage` holds
   words with boxes normalised to the image (0..1, top-left origin, the same frame as the PDF text
   layer) and a 0..1 confidence per word.
   - **Engine: Tesseract** (Apache-2.0) through **pytesseract 0.3.13** (Apache-2.0), using
     `image_to_data(..., output_type=Output.DICT, timeout=...)` and `get_tesseract_version()`.
     Verified against the 0.3.13 README and Tesseract 5.5.2 on 2026-12-01.
   - Both licences fit a commercial SaaS. docTR (Apache-2.0) was considered; it needs PyTorch and
     model downloads in every worker, too heavy for now. PyMuPDF OCR is AGPL (ADR 0029).
   - The binary is **optional** (`OCR_PROVIDER=tesseract|fake|none`, plus `OCR_LANGUAGES`,
     `OCR_TIMEOUT_S` and `TESSERACT_CMD`). Without it, `recognize` raises `OcrUnavailableError`
     with a message naming the missing binary. The graph stops trying OCR for that run and reads
     the scan with the vision task instead.
   - Tests use `FakeOcr`. One test runs the real engine when the binary is installed.
2. **Scans keep their OCR words.** The words a scan's page yields are saved on
   `document_pages.words`, with `"c"` holding each word's confidence and `has_text_layer` left
   false. Evidence boxes then work on scans in the Document review screen and in
   `write_extracted`, and a re-run doesn't OCR the page again.
   - Evidence from OCR words is tagged `ocr`.
   - Its quality signal is the mean OCR confidence of the matched words. Text-layer matches score
     1.0, and matches inside a word are scaled down.
3. **Thresholds per field type and tenant** (`extraction_thresholds`, migration 0022).
   - Each row holds one canonical field key with its threshold (`NUMERIC(5,4)`, at least 0.5 by
     CHECK and schema), method `manual|calibrated`, the calibrated precision, coverage, support
     and date, plus an optional note.
   - **No row means every value of that field type needs review**, which is the default.
   - Admins (`settings:manage`) manage them with `GET`, `PUT` and `DELETE` on
     `/api/v1/extraction/thresholds/{field_key}`. Updates need `If-Match`.
   - `POST /api/v1/extraction/thresholds/calibrate` takes scored, labelled examples per field
     type. It stores the lowest threshold whose accepted set reaches 99.5% precision with at least
     `min_support` examples (`app.ai.confidence.threshold_for_precision`), and reports the field
     types that don't qualify.
   - There are no global defaults. A workspace earns auto-accept from its own evals or reviewed
     fields.
4. **Evals** (`evals/`, a top-level package under ruff and mypy strict):
   - `evals/synth` generates shipments from randomised but valid master data. It covers 6
     industries and 13 origin and destination ports, with valid ISO 6346 containers,
     UN/LOCODEs, HS codes and IMDG pairs.
   - It builds 11 document types: PI, CI, PL, BL draft, booking confirmation, CoA, phytosanitary,
     CoO, MT700, DG declaration and payment advice.
   - It renders them with reportlab in 3 layouts and 3 fonts, with benign variations (legal-form
     punctuation, weight and HS formats, container spacing).
   - It degrades a share into image-only scans (seeded noise, skew, blur, low DPI, a stamp) and
     injects 10 labelled discrepancy kinds.
   - Ground truth is JSON with the printed quote of every field. Output is deterministic per seed.
   - The `evals/suites/{extraction,check}` runners drive the production graphs over in-memory
     ports. Extraction reports per-field precision and recall, auto-accept precision, coverage,
     ECE and cost per document. Check reports blocking recall and false-positive rate.
   - The deterministic variant runs in the normal suite with fake providers scripted from ground
     truth, including controlled misreads on scans and an independent second reading.
   - The real-model variant runs with `uv run pytest evals -m eval`. It is skipped unless two
     model families have API keys. It calibrates on half the set, measures on the other half, and
     writes JSON reports to `.scratch/evals/`.

## Consequences

- The M3 acceptance numbers (99.5% auto-accept precision, 60% coverage on clean documents and 35%
  on scans) can only be measured with real models and keys. The pipeline and the metric code are
  proven without them.
- Recalibration from reviewers' corrections (`field_corrections`) is the next step:
  `TODO(recalibrate)` adds a weekly job that feeds them into the calibrate endpoint's logic.
- Tesseract quality on low-DPI scans is modest. The vision task covers pages where OCR returns
  nothing. Pages OCR misreads go to review, because the quote isn't on the page or the second
  opinion disagrees.
