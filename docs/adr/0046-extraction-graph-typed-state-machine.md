# 0046 · ExtractionGraph and CheckGraph as typed state machines, checkpointed in our own RLS tables

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §6.1, §8.2, §8.6; ADR 0002 (LangGraph for short workflows, Postgres
  checkpointer for in-run resume only), ADR 0006, ADR 0013, ADR 0016, ADR 0031

## Context

The stack names LangGraph for short AI workflows with the Postgres checkpointer for in-run resume.
Checked on PyPI on 2026-12-01:

- `langgraph` 1.2.24 (MIT) pulls `langchain-core` 1.4.x, `langgraph-prebuilt` and `langgraph-sdk`
  into the worker image.
- `langgraph-checkpoint-postgres` 3.2.1 (MIT) needs **psycopg 3** (LGPL-3.0) and `psycopg-pool` with
  `autocommit=True` and `row_factory=dict_row`. We use asyncpg everywhere else, so it would add a
  second driver and a second connection pool per worker.
- `setup()` creates its own tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, and a
  migrations table). They have **no `tenant_id` and no row-level security**. The docs offer no
  schema or RLS option; isolation is by `thread_id` only.

A checkpoint holds the workflow state, and here that state is tenant data: extracted values,
quotes, page text. Storing it in tables without RLS breaks CLAUDE.md hard rule 1 and ADR 0006.
Wrapping the saver to add `tenant_id` and policies would depend on its private table layout, which
changes between releases.

Our workflows are short and linear with a few conditional exits. Code decides every transition,
and models only work inside nodes. We would use none of what LangGraph adds beyond that: no
`interrupt()` (an approval ends a run, ADR 0002), no streaming and no subgraphs.

## Decision

1. **A small typed state machine** (`app/ai/graphs/machine.py`, about 100 lines):
   - Named async nodes over one Pydantic state.
   - One routing function per node, which returns the next node or `END`.
   - A step limit, and graph checks when the machine is built.
   - An optional `checkpoint(step, state)` callback after every node.
   - `resume_after=<step>` to continue a run from where it stopped.
2. **Checkpoints live in the workflow's own RLS-protected run row.** `extraction_runs.state`
   (JSONB) and `current_step` are written in a short tenant transaction after each node. A Celery
   task that is redelivered after a worker crash (`acks_late`) finds the run still `running`, loads
   the state and resumes after `current_step`. No model call made before the crash is repeated.
   - A run the router deferred (providers down, budget) clears its checkpoint and starts again on
     retry, because the step that deferred never finished.
   - The worker retries deferred runs with exponential backoff (`autoretry_for`, at most 8 times).
3. **No transaction is held across a model call or OCR.** Every port call opens its own short
   tenant transaction (`WorkflowRepositories` / `workflow_scope`). The graphs themselves never
   touch the database. Their side effects go through typed ports (`ExtractionPorts`,
   `CheckPorts`), which the services implement. Tests and evals implement the same ports in memory.
4. **ExtractionGraph** has these nodes: load, identify_type, read_text, extract, locate_evidence,
   validate, second_opinion, score, write, trigger_check.
   - Type identification is deterministic first. The type the uploader chose is used as given.
     Otherwise title-zone keyword features decide, and the `document_type` reader on the decide
     tier is asked only when they can't. Unsure or unknown types end the run as `needs_review`.
   - A declared type that the page's title contradicts forces review of every field.
   - Text comes from the PDF text layer, else from OCR (ADR 0048), else from a vision model reading
     the page images.
   - Each value comes with a verbatim quote and a page. Boxes come only from
     `app.core.evidence.find_evidence` (no fuzzy matching). A quote that isn't on any page gets no
     box and goes to review (ADR 0031).
   - Values are normalised and validated with `app/validators`. SWIFT `YYMMDD` dates are read for
     `lc.*` fields.
   - A second opinion is asked from a different model family when a high-stakes field would not
     auto-accept on its own, or when a validator rejected the field. The graph checks that the
     provider really differs. Disagreement, a missing reading, or the same family all force
     review.
   - Signals are combined with `app/ai/confidence.combine`. A field auto-accepts only at or above
     its stored threshold with every guard passed (ADR 0048).
   - Values are written through `DocumentFieldService.write_extracted`, which re-checks the
     guards. Then the shipment's CheckGraph is queued.
5. **The routing tasks are added to `tasks.yaml`, each with its own versioned prompt:**
   - `document_type` (decide tier);
   - `document_fields` (fast tier);
   - `document_fields_payment` (fast tier; the only one with `allow_bank_details`, used for payment
     advices);
   - `document_fields_vision` (frontier tier);
   - `document_fields_second_opinion` (frontier tier, primary `gpt-6.2-astra`, fallback
     `gemini-4-carbon`);
   - `name_equivalence` (decide tier).

   All are quarantined readers (ADR 0016). `Reader.read` gained `prompt_vars`, which come from the
   registries only, never from document text.
6. **A document a reader flags as containing instructions to an AI** has every field it produced
   sent to review. The flag never changes routing, recipients or anything else.

## Consequences

- No new database driver, no tables outside RLS, and no checkpoint layout coupled to a library
  version. Graph code can change between deploys: an in-flight run resumes from a named node of
  plain JSON state, and an unknown step fails the run visibly.
- We give up LangGraph Studio visualisation and its retry helpers. The machine is small enough to
  test node by node (`tests/ai/test_extraction_graph.py`, `tests/ai/test_check_graph.py`).
- If a later workflow needs fan-out or streaming, revisit this ADR. LangGraph can adopt the same
  nodes as long as its checkpointer stays out of tenant data, or uses a saver we write over our
  RLS tables.
