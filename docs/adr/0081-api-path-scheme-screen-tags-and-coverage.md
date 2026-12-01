# 0081 · One API path scheme, screen tags (`x-screens`) and the API coverage check

- Status: accepted
- Date: 2026-12-01
- Implements: API_PLAN §0 rule 4; extends ADR 0065 (OpenAPI contract)

## Context

The API grew across parallel branches: some sales routes sat outside `/orders`, two endpoints a
letter apart did different things (`/shipments/{id}/check` vs `/checks`), actions were nouns
(`/reply-draft`, `/proforma`), path parameters were named three ways (`{lc_id}`, `{quote_id}`,
`{record_id}`). `docs/product/API_PLAN.md` was written by hand against 169 routes and drifted as
main grew to ~270. The frontend isn't wired yet, so renames cost nothing today (owner approved; no
aliases).

## Decision

### 1. The scheme

- Sales-side resources live under `/orders/…` (requirements, quotations, sales orders, purchase
  orders, and a shipment created from a sales order).
- `/payments` means payments received; money paid out will be `/outgoing-payments`.
- Collections are plural, kebab-case nouns. A path parameter is `{<singular resource>_id}` in
  snake case (`{letter_of_credit_id}`); natural keys keep their name (`{key}`, `{page}`,
  `{provider}`, `{unlocode}`, `{field_key}`, `{document_type_code}`, `{version_no}`).
- An action on a record is `POST …/{id}/<verb>` (kebab-case verb phrase). An action on a
  collection is `POST /<collection>/<verb>` (`/freight-quotes/compare`, `/rule-packs/install-starter`).
  Creating a sub-record is `POST …/{id}/<plural noun>`.
- The operationId (= function name, ADR 0065) follows the verb: `draft_reply`, `request_booking`.

### 2. Renames (no aliases: the old paths are 404)

| Before | After |
|---|---|
| `POST /sales-orders/{sales_order_id}/shipments` | `POST /orders/sales-orders/{sales_order_id}/shipments` |
| `POST /shipments/{shipment_id}/checks` (deterministic) | `POST /shipments/{shipment_id}/check-runs` (`create_shipment_check_run`) |
| `POST /shipments/{shipment_id}/check` (with AI review) | `POST /shipments/{shipment_id}/ai-check` (`ai_check_shipment`) |
| `POST /checks/run` | `POST /check-runs` (`create_check_run`) |
| `POST /discrepancies/{discrepancy_id}/correction-request` | `POST /discrepancies/{discrepancy_id}/request-correction` (`request_correction`) |
| `POST /inbox/threads/{thread_id}/reply-draft` | `POST /inbox/threads/{thread_id}/draft-reply` (`draft_reply`) |
| `POST /inbox/messages/{message_id}/payment-advice` | `POST /inbox/messages/{message_id}/suggest-payment` (`suggest_payment`) |
| `POST /orders/requirements/{requirement_id}/quotation-draft` | `POST /orders/requirements/{requirement_id}/draft-quotation` |
| `POST /orders/sales-orders/{sales_order_id}/proforma` | `POST /orders/sales-orders/{sales_order_id}/issue-proforma` |
| `POST /freight-quotes/{quote_id}/booking-request` | `POST /freight-quotes/{freight_quote_id}/request-booking` (`request_booking`) |
| `GET /realisation` | `GET /realisations` (`list_realisations`) |
| `POST /realisation/{record_id}/stages` | `POST /realisations/{realisation_id}/stages` |

Path parameters renamed (URLs unchanged, generated clients' argument names change):
`/letters-of-credit/{lc_id}` → `{letter_of_credit_id}`; `/generated-documents/{generated_id}` →
`{generated_document_id}`; `/document-templates/{template_id}` → `{document_template_id}`;
`/saved-views/{view_id}` → `{saved_view_id}`; `/rule-packs/{pack_id}` → `{rule_pack_id}`;
`/rule-suggestions/{suggestion_id}` → `{rule_suggestion_id}`; `/check-runs/{run_id}` →
`{check_run_id}`; `/check-rules/{rule_id}` → `{check_rule_id}`; `/freight-quotes/{quote_id}` →
`{freight_quote_id}`; `/incentives/{claim_id}` → `{incentive_id}`; `/outbox/{item_id}` →
`{outbox_item_id}`.

Kept: collection actions listed above, `/documents/generate` and `/documents/generate/preview`,
`/extraction/thresholds/calibrate`, `/shipments/{id}/exceptions/plan` (plans or re-plans the open
exception of a kind), `/payments/statements`, `/view-preferences/{page}/team`.

Deferred to the work that owns them (in flight in parallel, to avoid conflicting edits):
`POST /workspace/export`, `POST /workspace/delete`, `POST /workspace/delete/cancel` (to become
`POST /workspace/exports` and a `/workspace/deletion-request` resource),
`/workspace/members/{membership_id}` → `{member_id}`, `/workspace/data-requests/{request_id}` →
`{data_request_id}` (access and company setup); `/shipments/{id}/tasks` → generic `/tasks`
(record framework).

### 3. Screen tags

Every route that a plan row maps carries `x-screens` (sorted screen ids from the row's Screens
column, union over rows), set with `openapi_extra=screens("SHP-01", …)` from `app/api/screens.py`
(ids validated as `^[A-Z]{1,4}-\d{2}[a-z]?$`). Every route already had a summary and one tag
(ADR 0065); `tests/api/test_openapi.py` keeps enforcing both.

### 4. API coverage

`scripts/api_coverage.py` (`make api-coverage`) parses the plan's endpoint tables, expands the
shorthand (`GET/POST`, ` · `, `…/x`, siblings, `fields…`, `CRUD`, verb lists, `+ /x`), builds the
OpenAPI in-process and:

- rewrites every row's Status: `main` (all exist), `change` (a person said so and all exist, or only
  some exist — the missing ones are listed after `— missing:`), `new` (none exists); text in
  brackets is a person's note and is kept; rows without endpoints (prose) are left alone;
- regenerates §17 between `<!-- api-coverage:totals -->` markers: counts per status, new by phase,
  and the live routes no row maps;
- `--check` (`make api-coverage-check`, CI job `api-coverage`) fails when a row says `main` or
  `change` for an endpoint that doesn't exist, and warns when a route's `x-screens` differ from
  the plan; `--screens` prints the route → screens map;
- `tests/scripts/test_api_coverage.py` asserts the x-screens match the plan exactly, so a plan edit
  and the decorator change ship together.

## Consequences

- Plan statuses are computed, not typed: a person edits the Endpoint cell (and may write `change`
  with a note); the script does the rest.
- The shorthand is a small grammar; a cell it can't read yields no endpoints and keeps its status.
- Merging a branch that adds a route a plan row names will fail the x-screens test until the
  route gets its `screens(...)` (intended: the plan and the code stay in step).
