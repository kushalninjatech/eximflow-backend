# 0064 · Demo workspaces seeded through the real API, and the scripted walkthrough

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §15 (seed and demo data), §16 M7 acceptance (the five prompts on the demo
  tenant); extends ADR 0003 (imports on the same model), 0013 (router), 0055 (fake tracking provider)

## Decision

1. **`uv run python -m app.seed demo`** creates two synthetic workspaces: **Meridian Exports**
   (Mumbai/Mundra, India pack, INR, fiscal year from April, `Asia/Kolkata`) as BUILD_PROMPT §15
   describes, and **Nordhafen Handel GmbH** (Hamburg, EU, EUR, calendar fiscal year), an importer
   with two import shipments (`IMP-…`). Nordhafen proves the other trade direction on the same
   model and, next to Meridian, isolation: it holds a supplier with the same legal name as
   Meridian's own, and Meridian's people get 403 there. The data lives in `app/seed/demo_data.py`
   (pure, `.example` domains only), the flows in `app/seed/demo.py`, `demo_flows.py`, `demo_eu.py`.
2. **Through the API, not around it.** The seed drives the real FastAPI app in-process (ASGI) as the
   demo users (fake auth tokens `fake:<org>:demo_<role>`), so numbering, audit, events, the
   shipment coordinator, rule packs, approvals and permissions behave exactly as in production.
   What has no API runs through the real workflows: inbound email/WhatsApp via `IntakeService` +
   `IntakeGraph`, the EXP-0409 BL draft via rendering + `ExtractionRunner` + the check workflow,
   carrier events via the tracking service with the fake provider, learned memory via
   `MemoryService.propose`, the deadline follow-up via `FollowUpService`. Model answers come from
   `DemoAI`: the real `ModelRouter` (tasks.yaml, prompts, budgets, `ai_runs` recorded) over fake
   providers whose answers the seed sets before each step; document tasks answer from the
   `evals/synth` ground truth of the document being read. No key, no network, deterministic.
3. **Prototype references are pinned** with the numbering service (next value and current period):
   EXP-0384…0425, RFQ-0229…, QT-26-114 accepted into a sales order with PI/26-27/088 (EXP-0409),
   INV/26-27/0301… . The EXP-0409 BL draft is an `evals/synth` document built from that shipment's
   master data with two injected discrepancies: the HS code and the consignee's legal form
   (Rhein Chemie **AG** instead of GmbH).
4. **What a demo needs is present:** users for every role, parties of every kind with contacts,
   products including DG class 3, starter rule packs, 42 shipments across all stages and the
   §15 lanes with bookings, cut-offs (some within 24 h) and containers, generated PI/CI/PL, the
   synthetic BL with extracted fields and evidence boxes, open discrepancies and a correction
   request, ageing invoices (current to 90+ days), payments (in full, short by bank charges,
   partial, unallocated), RoDTEP claims (eligible and blocked), freight quotes and a selection
   decision, inbox threads (BL draft linked; RFQ with AI analysis; PO acknowledgement; promise;
   bank advice; WhatsApp question; a **lookalike-domain bank-change email, held**), pending
   approvals in every tab (deadline risk, money, decisions), automation policies with decided
   items, confirmed and proposed memory, and carrier tracking events on four shipments.
5. **Idempotent.** A finished workspace carries a `demo.seeded` event and is skipped. An
   interrupted run resumes: provisioning, members, parties (by name), products (by SKU), orders
   and shipments (by reference), emails (by provider message id), generated documents, quotes and
   claims are looked up before they are created.
6. **Development and test only.** `DemoWorld` refuses to run unless `APP_ENV` allows fakes; the
   seed never reads or writes real data, and every name, domain and number is invented.
7. **The walkthrough** (`app/seed/walkthrough.py`, `scripts/demo_walkthrough.py`) follows the
   prototype — Onboarding → Operations → Inbox → Orders (AI analysis re-run) → Approvals (approve
   with edits, allow similar) → Shipments (board by stage, calendar week) → Shipment file →
   Document review (fields with evidence, a correction) → Payments (ageing, the payment matched
   with bank charges) → Purser (the five suggested prompts, each answered with citations) →
   Automations — printing a transcript. In-process it scripts the fake model; against a running
   server (`--base-url`) the AI steps are skipped. It is an integration test
   (`tests/integration/demo/test_walkthrough.py`).

## Consequences

- `app.seed` imports `evals.synth` lazily for the synthetic PDFs: the demo needs the repository's
  `evals` package (present in development; production images don't run the demo).
- Re-running the walkthrough on the same database is safe; the approval it decides is reported as
  already approved.
