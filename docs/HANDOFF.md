# EximFlow backend — handoff to a new machine / new Claude Code session

*Originally written 2026-12-01 for a new machine; the current section below was rewritten 2026-12-06 and overrides everything under History.*

---

## Current state (2026-12-06)

Baseline: the T0 baseline of 2026-12-03 plus the ticket-wave merges since. The work is dispatched as tickets, not builds.

| Item | Value |
|---|---|
| Backend `main` (T0 baseline, 2026-12-03) | `2204ad6` (Build 3 + masters-ext + platform-access + pack-framework merged; full gate 17,675 passed + 3 fixed; Tally bridge 192 passed) |
| Backend `dev` when this section was written | `32ea1cb` (`main` = `stage` = `2204ad6` until the first release PR; check `git log origin/dev` for the live head) |
| Frontend `main` = `dev` = `stage` (T0) | `b06243c` (183 routes, vitest 2,664 green) |
| Migration head | `0585` (one head; `uv run alembic heads`) |
| OpenAPI | 615 paths / 870 operations (measured from `app.openapi()` on `dev`; the T0 figure was ~482 / ~666) |
| ADRs | `docs/adr/` runs to 0455 (0250 = owner decisions, December 2026) |

How to resume:

1. Read `CLAUDE.md` (hard rules), [`docs/AGENT_BRIEF.md`](AGENT_BRIEF.md) and [`docs/agents/TICKET_STANDARD.md`](agents/TICKET_STANDARD.md). Orchestrator state is in [`docs/agents/ORCHESTRATOR.md`](agents/ORCHESTRATOR.md); lessons in [`docs/agents/LESSONS.md`](agents/LESSONS.md).
2. Pick a GitHub ticket labelled `status:agent-ready` (epics #2 to #15, id ranges per epic; the plan is in [BUILD_PLAN](product/BUILD_PLAN.md) and the epic bodies). One ticket = one branch = one PR to `dev`.
3. Verify with the scoped commands in the ticket; the full gate runs on `dev`, not per ticket.
4. Git flow: ticket branch, PR, `dev`, `stage`, `main` (production). Agents do not push or merge; the orchestrator does. Owner decisions: [ADR 0250](adr/0250-owner-decisions-2026-12.md).
5. Plans: [GLOBAL_PLAN](product/GLOBAL_PLAN.md), [AI-agentic](plans/AI-agentic.md). The autonomy-gates WIP that used to sit in a worktree is now an E05 ticket.

Machine notes learned the hard way:

- **GitHub push:** SSH host `github.com` authenticates as `kushalninjatech` (repo owner). The `gh` CLI account `kushaldulani` has no push rights; use `git@github.com:` remotes and do not use HTTPS for pushes. Never commit secrets or real customer data.
- **Docker Desktop on macOS:** the testcontainers Ryuk reaper cannot start, so `tests/integration/conftest.py` sets `TESTCONTAINERS_RYUK_DISABLED=true`. Killed runs can orphan containers; remove only ones you started. Docker runs go through `scripts/agents/docker-gate.sh` (3 at a time machine-wide).
- **Ports:** compose publishes Postgres on 55432 and Redis on 56379; Qdrant 6333, RustFS 9000/9001.
- **WeasyPrint** needs Pango: set `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib` on macOS.
- **Load:** at most 3 backend test gates and one Playwright run (2 workers or fewer) at a time, or the laptop overheats. Use `<worktree>/.scratch/` (gitignored) for scratch files.
- **zsh** does not word-split unquoted variables; use `set -o pipefail` when piping tool output.

---

## History

Everything below is historical. Counts, "next free" ids and branch states in it were true when written and are no longer current.

## Status update — Build 3 round paused (2026-12-02, ~09:00 IST)

The owner paused the round. Nothing is running: every agent, test run and combined test run was stopped. This section overrides everything below where they differ. Plans: [BUILD_PLAN](product/BUILD_PLAN.md) (all 215 Build Map rows, now with global G1–G5 waves), [GLOBAL_PLAN](product/GLOBAL_PLAN.md), [AI-agentic](plans/AI-agentic.md), ADR 0210.

### Where the code is

- **`main` = 2519e5c.** This round has not reached `main` yet.
- **Integration branch `merge/build-3` = 7fc48a7, pushed.** It holds 17 merged branches plus lead fixes.
- **Migration chain (one head):** 0057 → 0061 → 0064 → 0123 → 0120 → 0062 → 0063 → 0072 → 0059 → 0073 → 0121 → 0071 → 0058 → 0060 → 0143 → 0065. Migrations were re-chained at each merge, so file numbers aren't in chain order. Every migration test reads its parent from the chain.
- **No combined full test run has finished yet.** One started on 9c2940e (15 branches) and was stopped at about 25% when the round paused. Each branch passed its own full test run, or targeted Docker runs after integration, as listed below.
- **API plan:** 252 rows and 608 routes on 7fc48a7; 259 rows and 640 routes with masters merged.

| Merged on `merge/build-3` | Wave | Migration | ADRs | Evidence |
|---|---|---|---|---|
| router-ext | AG1.5 | — | 0013 amendment 1 | 13197 passed |
| setup-gaps (tax IDs per pack, 2FA policy, onboarding, sign-up screening, `POST /dev/workspaces`) | B3B | 0061 | 0119–0120 | 13280 passed |
| packs-close-out (programmes per pack, VERIFY register) | B3B | 0064 | 0126–0127 | 13678 passed |
| ai-metering | AG1.4 | 0123 | 0214 | 13252 passed |
| desk-runtime | AG1.1 | 0120 | 0211 | 13241 passed |
| money-gaps (advances, payments out, realised FX, owner dashboard) | B3B | 0062 | 0121–0123 | 13180 passed, 1 flaky failure (fixed) |
| documents-gaps (beneficiary certificate, shipment advice, consistency view, label catalog) | B3B | 0063 | 0124–0125 | 13233 passed |
| sell-extras (buyer PO, samples, LC terms sheet, pack rates in costing) | P1-W1 | 0072 | 0136–0138 | 13270 passed |
| import-balances (six open-balance kinds) | B3A | 0059 | 0112–0114 | 13323 passed, load timeouts |
| buy-stock (receipts, lots, stock, supplier bills, import POs) | P1-W1 | 0073 | 0139–0141 | 13288 passed |
| shadow-mode | AG1.2 | 0121 | 0212 | 5503 hermetic + 428 Docker passed |
| product-quality (specs, certificates, suppliers, inspections, CoA) | P1-W1 | 0071 | 0133–0135 | 5198 hermetic + 296 Docker passed |
| reports (catalogue, 7 P0 reports, exports, saved views) | B3A | 0058 | 0109–0111 | 13172 passed; Docker on merge 66 passed |
| tally-bridge (sync API, bridge keys, Windows bridge package) | B3A | 0060 | 0115–0118 | Tally Docker 188 + bridge 192 passed |
| evals-v2 (timelines, desk runner, pass^k, gates.yaml, judge rule, AI-off suite, nightly) | AG1.6 | — | — | 894 + 75 Docker passed |
| screening (sanctions lists, holds, list-writer role) | G1 | 0143 | 0234 | 15258 passed; Docker on merge 52 passed |
| acceptance (13-step AI-off core v1 test, IN + EU exporters) | B3B | 0065 | 0128–0129 | 32/32 steps, no xfail; Docker on merge 38 passed |

Lead fixes on `merge/build-3`:
- BUILD_PLAN made global from day one (641ed4d).
- XLSX import templates are byte-stable across the clock (a76339e).
- `api_coverage` status notes no longer gain a pair of brackets each run (689d550).
- Customs tests read today's date, and webhook tests build their timestamps, when the test runs rather than at import (a3fbe4f).

### In flight (not on `merge/build-3`)

1. **masters-ext (P1-W1, migration 0070, ADRs 0130–0132).** The merge of `int/masters-ext-2` (5183b70) into `merge/build-3` is **in progress and uncommitted** in worktree `eximflow-wt/merge-build-3`.
   - All conflicts are resolved and the static checks pass.
   - 0070 is re-chained onto 0065.
   - Sales-order confirmation runs (BuyerPoGate, SanctionsConfirmGuard), then the credit hold. The new `app/services/screening/confirm_guard.py` adapts screening to the `ConfirmGuard` protocol.
   - `receivables.next_ref` keeps the CI's printed number and the per-entity series.
   - **Next:** run the Docker suites for screening, masters, buying, sales, the acceptance test and migrations; then commit.
2. **platform-access (P1-W1, migration 0075, ADRs 0145–0147).** `int/platform-access-2` at f0e5bbb is ready to merge.
   - Re-chain 0075 onto the head at merge.
   - Reports and product quality are now under `field_visible`, with AST guards.
   - It flags 2 product-quality Docker tests that post a random `lot_id` and are now refused by the FK to `lots`. Make those tests create real lots.
3. **pack-framework (G1, ADR 0230).** `feat/pack-framework` at d3ee027, which already merges `merge/build-3`@9c2940e, is committed. Its full test run was stopped at 22%, so it isn't gated yet.
4. **autonomy-gates (AG1.3, migration 0122, ADR 0213).** Started and stopped within minutes. The worktree `eximflow-wt/autonomy-gates` (from 3e19942) has 5 uncommitted files of early work.
5. **Not started:**
   - G1 calendars (0141/0232), invoice-tax (0140/0231), retention-residency (0142/0233) and import-core (0145–0146/0236). Base them on `merge/build-3` after pack-framework merges.
   - AG2–AG6, P1-W2, P1-W3, P2 and G2–G5.

### Follow-ups found this round

- Tally sync must skip `imported_records`, in `TallySyncEngine.reconcile_*` and `build`; otherwise opening invoices get duplicated in Tally.
- Entity scoping for raw `text()` reads (reports, owner dashboard). Members limited to one entity must not see other entities' rows.
- Intake's deterministic screen misses bank-change phrases in Vietnamese and Indonesian, and some injection phrasings (JSON tool calls, "endpoint swap"). The AI reader caught every case, and no case led to an action. The due-date parser reads only English.
- Webhook events still to add: supplier bills, payments out, lot allocations, advances, samples.
- Local demo DB: create role `eximflow_screening_lists` (see `infra/postgres/init.sql`) as superuser **before** `make migrate`.
- Four orphaned testcontainer stacks (16 containers) were left by the stopped runs. Removing them needs the owner's approval.

### Process rules learned this round (keep them)

- **At most 3 full gates at once on this machine** (owner's rule). Agents run narrow test selections wrapped in `timeout`; the lead runs one combined full gate per batch.
- **Agents can't `git push` or `git merge`; the permission classifier blocks both.** The lead does every merge.
  - For a semantic conflict, the lead starts the merge on an `int/<name>` branch in a fresh worktree.
  - The agent resolves it there and concludes with `git commit`.
  - The lead pushes only `merge/build-3`.
- Every "to verify" note (CLAUDE.md rule 11) needs an entry in `docs/reference/verify_register.yaml` (`make verify-report-check`, ADR 0127).
- Re-chain each migration at merge, and keep migration tests reading their parent from the chain.
- Resolve an API_PLAN conflict hunk by hunk, never by taking one side's whole file; then run `make api-coverage`, which is now idempotent.
- Watch for conflict hunks that split a dict or a call: restore the shared closing brace or bracket.

### Owner decisions added this round

- **Screening (ADR 0234 §5):**
  - written consent for UN and SECO commercial reuse (lists built but off)
  - EU FSF login token
  - the confirmed-match policy: currently the safe default, where confirmed keeps the hold and an owner authorises with a reference
- **Sign-up screening (ADR 0120):** Russia is refused. The Belarus and Kherson/Zaporizhzhia scope needs a lawyer.
- **Shadow mode cost:** shadow runs make real model calls at our cost, with no allowance cap.
- **AI setup:** a speech-to-text vendor, and the AI regions for the India cell.
- **Tally:** a Tally Prime test instance (`ENG-TALLY-XML`).
- **Still open from before:** billing provider, production cells, paid services, a Clerk account.

### Resume order

1. Finish the masters merge (Docker suites, then commit). Merge `int/platform-access-2` and re-chain 0075. Fix the two product-quality lot tests. Merge pack-framework.
2. Run one combined full gate on `merge/build-3` (respecting the cap of 3).
3. Upgrade the local demo DB (create the screening role first), run the demo walkthrough, fast-forward `main` and push.
4. Start the rest of G1 from `merge/build-3` and resume autonomy-gates. Then AG2 and P1-W2.

---

## Status update — Build 2 merged (2026-12-01/02, new Mac)

Build 2 (core v1, C0–C6) is on `main` (merge branch `merge/build-2`). This section and the Build 1 one below override §2–§5 where they differ.

- **Merged (rolling integration, one branch at a time):** `feat/import-wizard` (C0), `feat/products-pricing` (C1), `feat/customs-lc-bank` (C4), `feat/documents-messages` (C1–C3), `feat/sales` (C1), `feat/composio-hardening`, `feat/money-india` (C5–C6), `feat/shipment-execution` (C2). Each ships an AI-off end-to-end test of its phase's exit flow (SCOPE_OF_WORK §8).
- **API plan:** 487 live routes; core v1 endpoints still `new`: 12 (C0 billing — provider not chosen; C7 reports and Tally bridge — Build 3). C1–C6: 0.
- **Migration chain:** `… 0040 → 0056 → 0050 → 0054 → 0053 → 0051 → 0055 → 0052 → 0057` (head `0057`). Migrations that change shared CHECK lists (subject types, document types, approval routes) **extend the live constraint** and downgrade only their own values; keep that rule. Next free migration id: **0058**; next free ADR: **0109** (historical).
- **Fixed during review/merge:** supplier-PO documents leaked to roles without cost visibility (now 403 `costs_hidden` everywhere, incl. attachments at compose/approve/dispatch time); accepting a quotation with `issue_pi` now drafts the PI document; Composio live sends could never work (no toolkit version pinned — `ToolVersionRequiredError`) plus Gmail attachments, Outlook recipients, WhatsApp template variables and inbound attachments (ADR 0108; `scripts/composio_smoke.py` for the first live run); linked incentive claims now refresh when a customs declaration changes; the scheduler's due-work scans could starve tenants beyond the 500-per-scan cap (0057 orders by oldest due item).
- **Owner checks pending (TODO(verify) in packs):** IN customs formats (port code, SB number, scheme codes, SB types), DGFT e-BRC file headers, 2026 RBI realisation-period rules, AD code length, RoDTEP cap source, ITC-HS full list licence (35 verified lines shipped); Composio items that need a live account (see ADR 0108).
- **Next:** Build 3 — reports catalogue + data + exports (C7), remaining import kinds, Tally bridge; then P1/P2 waves; final handover.

## Status update — Build 1 merged (2026-12-01, new Mac)

Build 1 is on `main` (merge branch `merge/build-1`). This section overrides §2–§5 where they differ.

- **Merged:** `fix/seed-resume` (fresh-machine fixes), `feat/ai-toggles`, `feat/record-framework`, `feat/access-company`, `feat/status-tracks`, `feat/party-subrecord-get`. Each feature branch first merged the integration branch into itself (its own agent resolved the conflicts and re-ran the full gate); the lead then fast-forwarded. This "rolling integration" replaced the lead-resolves-everything procedure of §7 and is the process to keep.
- **Migration chain:** `… 0026 → 0031 → 0043 → 0041 → 0042 → 0040` (head `0040`). Next free migration ids: Build 2 uses `0050`–`0059`. Next free ADR: **0082**.
- **Fresh-machine fixes (all on main):** `python -m app.seed demo` creates the local bucket and resumes an interrupted run; a blank optional secret in `.env` (`KEY=`, as `.env.example` ships them) means "not configured"; `make run/worker/test` set the Pango library path on macOS themselves (macOS strips `DYLD_*` from `make`/`sh`, so passing it from outside never worked — the gate now runs the real-PDF tests).
- **Audited during merge:** record-framework's notification emails are an internal outbox action kind (to member addresses from master data, no approval); the dispatcher re-checks at send time that the recipient is still an active member with the same email and read access (ADR 0076 amendment 1). Access-company fixed full bank account numbers being stored in plaintext in `idempotency_keys` (any environment that ran an earlier build with real data must purge that table).
- **Next:** Build 2 (§3) — six agents plus a seventh for the import wizard's invalid-row fixing and templates (C0 per SCOPE_OF_WORK; the remaining import kinds stay in Build 3). Billing (`/billing`) waits for the owner to choose a provider.

---

## Prompt for the new chat

> You are the lead engineer continuing EximFlow's backend (repo `git@github.com:kushalninjatech/eximflow-backend.git`). A previous Claude Code session on another Mac built most of it with parallel agents in git worktrees. Read `docs/HANDOFF.md` (this file) completely first, then `CLAUDE.md`, `docs/AGENT_BRIEF.md`, every ADR in `docs/adr/`, `docs/product/SCOPE_OF_WORK.md`, `docs/product/API_PLAN.md` and `docs/BUILD_PROMPT.md` (amendments at the top override the rest; ADRs override the brief).
>
> Then:
> 1. Set up the machine (section 5 of HANDOFF.md) and verify `EXIMFLOW_REQUIRE_DOCKER=1 make check` on `main`.
> 2. Finish Build 1 (section 4): the four Build 1 branches were stopped mid-way and pushed; bring each up to date with `main`, finish it (fresh agents in their own worktrees, continuing from the existing commits), get each gate green.
> 3. Merge Build 1 into `main` with the merge procedure (section 7), full Docker gate, push.
> 4. Continue with Build 2 and Build 3 (section 3), same process.
>
> Work rules that came from the owner: always use a separate git worktree per piece of work (never edit `main` directly); use parallel agents for independent work; production-ready code only, tested properly at every layer (unit + Docker integration, tenant isolation, failure paths); verify third-party APIs against current docs before using them; push to GitHub over SSH; the owner has granted broad permissions but ask before adding paid services or new production infrastructure. Report progress concisely. The goal is the best back-office product in the import/export industry.

---

## 1. What EximFlow is

A multi-tenant SaaS that runs the trade back office of exporters, importers and merchant traders worldwide (India first): one record per trade from enquiry to cash and incentives, documents generated from that record, every deadline tracked, AI that reads email/WhatsApp/documents, checks documents, drafts the next action, chases payments — with a person approving anything that leaves the company. Four repos (ADR 0001): `eximflow-backend` (this), `eximflow-frontend` (Next.js, not started), `eximflow-landing`, `eximflow-app` (Expo, later). The backend publishes OpenAPI (`make openapi`) for the clients.

## 2. What is done

### Branches and where things live (as of this handoff)

| Ref | Commit | Contents | Pushed? |
|---|---|---|---|
| `main` | `2e67109`+ | Waves 0, A, B and C (everything up to M12: demo tenant & wiring, production hardening, `docs/product/`, this handoff). Wave C full Docker gate: 10,127 passed + 1 guard fix | yes |
| `merge/wave-c` | = `main` | Integration branch used for wave C; Build 1 merges go into a new `merge/build-1` from `main` | yes |
| `feat/status-tracks` | `1965479` | Build 1 — D5 status tracks. Code + tests + ADRs 0071–0073 + migration 0040 committed; **final gate was running when stopped — not confirmed green** | yes |
| `feat/record-framework` | `e5d9f42` | Build 1 — record framework + archive rename. 3 real commits + **1 WIP commit (11 files saved as-is when stopped, unreviewed)**; ADRs 0074–0076, migration 0041; gate not run on the WIP | yes |
| `feat/access-company` | `925c153` | Build 1 — access & company setup. Code + tests + ADRs 0077–0079 + migration 0042 committed; **final gate was running when stopped — not confirmed green** | yes |
| `feat/ai-toggles` | `00e8634` | Build 1 — AI switches, route renames, `scripts/api_coverage.py`, x-screens, ADRs 0080–0081, migration 0043, hard rule 12. **Final gate was running when stopped — not confirmed green** | yes |
| `feat/demo-wiring`, `feat/hardening` | | Already merged into `merge/wave-c` | yes |

All four Build 1 agents were **stopped by the owner at 16:54 IST** for the machine move; their branches were pushed afterwards (above). Nothing else is pending on the old Mac. Always `git fetch --all` first.

### Modules built (all with Docker integration tests, RLS, audit/events)

| Area | Highlights | ADRs | Plan |
|---|---|---|---|
| M0 foundations | apollo-style layered layout, settings, problem+json, logging/redaction, OTel, health/readiness, CI | 0001–0008 | `docs/plans/M0.md` |
| Foundation (M1) | tenants/users/identities (global), memberships + RBAC, Clerk/OIDC auth (`o.id`/`org_id`), request txn committed before response, If-Match 428/412, Idempotency-Key, cursor pagination, audit (partitioned), events, outbox, timers, scheduler SECURITY DEFINER lookups (tenant ids only), numbering series (fiscal-year resets), parties/contacts/addresses, products/DG | 0009 | `docs/plans/M1.md` |
| Reference data | 11 global tables (countries, currencies, ~9.6k ports with coords, Incoterms, UN/ECE units/packages, ISO 6346 types, IMDG classes, HS), `python -m app.seed reference` | 0017–0018 | `docs/reference/DATA_SOURCES.md` |
| AI core | ModelRouter (decide/fast/frontier, tasks.yaml), Anthropic/OpenAI/Gemini/Jev adapters + fakes, structured output w/ retry/fallback/needs_review, budgets, PII redaction, prompt registry, quarantined readers, calibration, embeddings, Qdrant `VectorRepository` (tenant-forced) | 0013–0016 | README "AI core" |
| Validators + 19 country packs | ISO 6346, UN/LOCODE, HS, IBAN/BIC, DG, Incoterms rules, dates, Decimal arithmetic, units, phones; packs `_global, IN, AE, EU, US, CA, MX, CN, VN, ID, TH, BD, KR, JP, ZA, KE, NG, EG, MA` | 0010–0012 | `docs/reference/country-packs.md` |
| Shipments (M4) | stage machine (being replaced by D5 tracks), single-writer `ShipmentCoordinator`, risk, bookings/cut-offs/containers/lines/milestones/tasks, cut-off reminders, list/board/timeline/calendar/map, view prefs, saved views | 0020–0022 | — |
| Orders (M8) | requirements → quotations → sales orders/PI → POs, exact pricing per ISO 4217 minor units, boards with sums, cost visibility | 0023–0025 | `docs/plans/M8-orders.md` |
| Approvals/outbox/SSE (M5) | approvals, autonomy policies, NEVER_AUTOMATIC set, outbound scanner, dispatcher with undo window/backoff/idempotency, `/stream` SSE with replay | 0026–0028 | — |
| Documents (M3 base) | upload, sha256 storage, versions, pypdfium2 rendering (not AGPL PyMuPDF), canonical fields, evidence boxes, review API | 0029–0031 | `docs/plans/M4-documents.md` |
| Rules/checks/LC (M6) | rule-pack engine (required documents), deterministic check engine (100% blocking recall, 0% FP on golden set), MT700 parser, LC amendments | 0032–0034 | — |
| Integrations (M2 base) | Composio email/WhatsApp, signed idempotent webhooks, messages/threads (partitioned), security screen (lookalikes, bank-change), Clerk webhooks, Excel/CSV import with AI column mapping (11/12) | 0035–0037 | — |
| Glue | real cross-module FKs, durable sent-key delivery via Composio, required documents per shipment + docs→customs guard, maintenance jobs (partitions, purges, timer parking), ops summary, M5 demo e2e | 0040–0042 | — |
| Payments (M10) | invoices, payments received, matching (partials, bank charges, FX), ageing, reminders via approvals, realisation + incentives via packs (e-BRC never filed automatically) | 0043–0045 | `docs/plans/M10-payments.md` |
| Extraction + check workflow (M3/M6) | OCR port (Tesseract optional), typed checkpointed state machine (not LangGraph: its checkpointer lacks tenant RLS), evidence never invented, second opinions, thresholds, synthetic doc generator + eval suites (`evals/`) | 0046–0048 | `docs/plans/M4-extraction.md` |
| Intake (M2) + RFQ analysis (M8) | Smart inbox state machine, intent/link/commitments, holds on phishing/injection, RFQ AI analysis, eval suite | 0049–0051 | `docs/plans/M2-intake.md` |
| Compose + follow-ups (M5) | Jinja2 sandbox → HTML → WeasyPrint PDF, DOCX/XLSX, byte-for-byte master-data agreement, finalize gated by checks, follow-up escalation ladder | 0052–0054 | — |
| Tracking + freight (M9) | Terminal49 adapter + DCSA skeleton, DCSA event mapping, ETA/roll detection, free days, exception planner, freight quotes/landed cost | 0055–0057 | `docs/plans/M9-tracking-freight.md` |
| Purser + memory (M7/M11) | tool-use planner (Claude only), taint rule for untrusted content, citations, memory with confirmation gate, learning from edits, skills with eval gating | 0058–0062 | `docs/plans/M7-M11-purser-memory.md` |
| Demo + wiring (wave C) | `python -m app.seed demo` (Meridian Exports + EU importer Nordhafen Handel), `scripts/demo_walkthrough.py` (11 screens), cross-module e2e tests, OpenAPI conventions; Purser flake root-caused (PII redaction masked ids) | 0063–0065 | `docs/plans/demo-wiring.md` |
| Hardening (M12, wave C) | Dockerfile (non-root, Pango, optional Tesseract), compose `app` profile, ASVS L2 map + fixes, field-level encryption of bank details, tenant export/delete with retention, Locust load tests (read p95 230 ms at 0.1 scale), OTel metrics, 9 runbooks, restore drill, migration round-trip check | 0066–0068 (+0069/0070 **proposed**) | `docs/plans/M12-hardening.md`, `docs/security/ASVS-L2.md`, `docs/runbooks/` |

Numbers at handoff: ~270 routes on main (more on merge/wave-c), ~10k tests (8.7k hermetic + 1.2k Docker integration), migrations 0001→0031 in one chain on merge/wave-c, ADRs 0001–0070.

## 3. What we still have to build

The product plan lives in `docs/product/`:
- `SCREEN_INVENTORY.md` — 322 screens (ids like QUO-02, SHP-11).
- `API_PLAN.md` — every screen mapped to endpoints with status (`main`/`change`/`new`). It was written when main had 169 routes; Build 1's `scripts/api_coverage.py` (feat/ai-toggles) refreshes it from the live OpenAPI — use `make api-coverage` once merged.
- `SCOPE_OF_WORK.md` — phases C0–C7 (core v1), P1, P2, AI, with an acceptance flow per phase (turn each into an end-to-end test).
- `CORE_PRODUCT_CHECKLIST.md` — domain requirements and decisions D1–D7.

Owner decisions taken:
- D5 **approved**: shipment status becomes four parallel tracks (ops / documents / money / regulatory) — Build 1.
- D6: AI is NOT paused (already built); every AI feature behind env + per-tenant switches (`AI_ENABLED` + per feature), manual paths always work. D7: "every AI action has a manual twin" becomes a hard rule.
- Route renames to one consistent scheme now (no aliases). `deleted_at` → `archived_at` everywhere; DELETE archives and returns 409 with dependents.
- Global scope (not India-only), four repos, Clerk auth, Qdrant, apollo-backend layout, country packs, cells.

Build sequence (each "build" = a wave of parallel agents, one worktree each, merged + gated before the next):

**Build 1 — shared foundations (RUNNING at handoff)**
1. Status tracks (D5) — `feat/status-tracks`, migration `0040` (down `0031`), ADRs 0071–0073.
2. Record framework (files/tasks/comments/history/notifications/exports/lookup/search/interactions on any record; archive rename) — `feat/record-framework`, migration `0041`, ADRs 0074–0076.
3. Access & company (PATCH /me, signature, Clerk invitations, roles, approval limits, registrations via packs, company + party bank accounts with second-person verification, party summary, payment terms) — `feat/access-company`, migration `0042`, ADRs 0077–0079.
4. AI toggles + route consistency + API coverage script + `x-screens` OpenAPI tags — `feat/ai-toggles`, migration `0043` only if needed, ADRs 0080–0081.

**Build 2 — core v1 C1–C6 (6 parallel agents)** — scope per API_PLAN sections:
- Products & pricing (§4): classifications per pack, units, packings, price history, national tariff search, price lists + lookup. (C1)
- Sales (§5): pipeline, cost sheets + Incoterm costing calculator, quotation versions/diff, margin approval, buyer counter-offers, SO amend/line cancel/fulfilment, PI as a generated document. (C1)
- Shipment execution (§7, on the new tracks): booking rollover/cancel, container edits, VGM (+ document), packing list builder (packages table), transport documents (BL draft→issued→released), manual requirements, shipment summary. (C2)
- Documents/templates/messages (§10, §13): metadata edit/archive, attach to any subject, data/preview/finalize/revise/versions/diff, letterhead templates per doc type, message composer (`POST /messages` via outbox; a person sending counts as approval), message templates, inbox reply/assign/save attachment. (C1/C3)
- Customs, LC & bank (§8, §9): CHA job + checklist review, customs declarations + events (LEO/EGM/OOC) validated by packs, LC edit/transitions/scrutiny/links/utilisation, bank submissions + discrepancies + acceptance/maturity. (C4)
- Money & India post-shipment (§11, §12): invoice edit/finalize/cancel, credit/debit notes, undo allocation, ageing route, reminders list, FX edits, IRMs + allocation, e-BRC import, country-pack parameter endpoints. (C5/C6)

**Build 3 — C7 + P1/P2**: reports catalogue + report data + export jobs, import wizard kinds + invalid-row fixing + templates, Tally bridge endpoints (+ Windows bridge per BUILD_PROMPT §13), then P1 waves (imports/landed cost, stock/lots/QC, forward contracts, margin, licences AA/EPCG, claims/insurance, screening, share links, custom roles, playbooks, split/merge, inland trips) and P2 (portals, designer, bank facilities, supplier RFQs). Finish with a final handover document (setup, architecture map, module map, acceptance evidence per milestone, open items).

## 4. State at handoff: Build 1 stopped mid-way

All four Build 1 agents were stopped on the old Mac (owner's decision) and their branches pushed. All four branch from `c89e059` (wave C merge), not from current `main` — merge `main` into each first (small: only docs + one test allowlist line differ).

| Branch | State when stopped | What the new session should do |
|---|---|---|
| `feat/status-tracks` @ `1965479` | Implementation, tests, ADRs 0071–0073 and migration 0040 committed; was running its final gate | `git merge main`, run `EXIMFLOW_REQUIRE_DOCKER=1 make check`, fix failures, then merge. It changes many modules (91 files): every reader of the old `stage`, the demo seed, tracking/payments/documents signals |
| `feat/record-framework` @ `e5d9f42` | 3 commits of real work; the last commit is a **WIP snapshot of 11 uncommitted files** taken at stop time (unreviewed, may not compile) | Review the WIP commit first (`git show e5d9f42`), finish or revert it, then gate. Includes `deleted_at`→`archived_at` across all tables (migration 0041) — conflicts with the other branches' code that uses `deleted_at` are expected at merge |
| `feat/access-company` @ `925c153` | Implementation, tests, ADRs 0077–0079, migration 0042 committed (incl. a round-trip fix); was running its final gate | Merge `main`, gate, fix, merge |
| `feat/ai-toggles` @ `00e8634` | Implementation, tests, ADRs 0080–0081, migration 0043, CLAUDE.md hard rule 12, refreshed API_PLAN via `scripts/api_coverage.py`; was running its final gate | Merge `main`, gate, fix, merge. It renamed routes (ADR 0081): other branches' new routes must follow the scheme — rerun `make api-coverage` after merging everything |

Merge order recommendation for Build 1: ai-toggles (route scheme) → access-company → record-framework (archive rename touches everyone) → status-tracks (biggest), each followed by static gates + hermetic tests; then one full Docker gate on the combination; re-chain migrations 0040–0043 onto `0031` (one head). Expect the same conflict classes as section 7. Re-run `make api-coverage` and commit the refreshed `docs/product/API_PLAN.md`.

To continue a stopped branch with a fresh agent: give it the branch's worktree, tell it to read its own commits and ADRs first, "continue from the existing commits; don't redo work", plus its original scope (section 3 Build 1) and the standard ending (gate green, report per the brief).

Old-Mac leftovers (not needed on the new Mac): testcontainers stacks and pytest processes from the stopped runs may still be running there; on the old Mac, stop them with `docker ps` (remove only `postgres:16.16-alpine`, `redis:7.4.12-alpine`, `qdrant/qdrant`, `rustfs/rustfs` containers NOT named `eximflow-*`) and close the terminals.

Not in git (old Mac only):
- `eximflow-claude-code-kit/` (original kit: CLAUDE.md, BUILD_PROMPT.md, schema_v0.sql) — all copied into this repo already (`CLAUDE.md`, `docs/BUILD_PROMPT.md`, `docs/reference/schema_v0.sql`).
- `/Users/kushaldulani/Documents/projects/nt/eximflow/{brand,keyframes,film}` — brand assets and marketing video work, not used by the backend.
- `/Users/kushaldulani/Documents/projects/nt/apollo/apollo-backend` — the style reference (ADR 0008). Clone it on the new Mac too and update its path in `docs/AGENT_BRIEF.md` if it differs.
- `.env` (never committed; recreate from `.env.example`), local Docker volumes, agent transcripts.

## 5. New Mac setup

```bash
# tools: git, gh, uv (latest), Python 3.12, Docker Desktop, Homebrew pango (WeasyPrint) and optionally tesseract
brew install pango tesseract
git clone git@github.com:kushalninjatech/eximflow-backend.git && cd eximflow-backend
git fetch --all
git checkout main                    # most recent integrated, gated state
uv sync
cp .env.example .env
make up && make migrate && uv run python -m app.seed reference && uv run python -m app.seed demo
make run                             # http://localhost:8000/api/v1/readyz · /docs
EXIMFLOW_REQUIRE_DOCKER=1 make check # the gate (~15 min; integration tests use testcontainers)
```

Machine notes learned the hard way:
- **GitHub push:** SSH host `github.com` authenticates as `kushalninjatech` (repo owner). The `gh` CLI account `kushaldulani` has NO push rights to this repo; use `git@github.com:` remotes. The repo is **public** — never commit secrets or real customer data.
- **Docker Desktop on macOS:** testcontainers' Ryuk reaper can't start → `tests/integration/conftest.py` sets `TESTCONTAINERS_RYUK_DISABLED=true`. Killed test runs can orphan containers; remove only ones you started.
- **Ports:** compose publishes Postgres on **55432** and Redis on **56379** (5432/6379 are often taken by Homebrew services); Qdrant 6333, RustFS 9000/9001.
- **Local S3 is RustFS** (MinIO stopped publishing images; ADR 0007).
- **WeasyPrint** needs Pango; on macOS set `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib` for the 2 real-PDF tests (they skip otherwise). The Dockerfile includes Pango.
- **Shell:** zsh doesn't word-split unquoted variables; use `set -o pipefail` when piping tool output (an early commit slipped through because `mypy | tail` hid the exit code).
- Heavy parallel test runs push load average to ~60 on a laptop; tests are slow but correct. Agents must use private scratch dirs (`<worktree>/.scratch/`, gitignored).

## 6. How the work is organised (process to keep)

- **Agent brief:** `docs/AGENT_BRIEF.md` — every agent reads it first (worktree-only work, layout, foundation building blocks, migration rule, tests, gate, report format, product standards).
- **Agent prompts:** each agent gets: worktree path + branch, migration revision id + down_revision, reserved ADR numbers, docs/sections to read, a numbered build list, tests required, "finish with `EXIMFLOW_REQUIRE_DOCKER=1 make check` green and report per the brief". The Build 1 prompts are summarised in section 3; write Build 2 prompts the same way from API_PLAN sections (one agent per row group, its own tables).
- **ADR numbering:** reserve a range per agent (next free after Build 1: **0082**). Migration ids: next free **0044** (Build 2 can use 0050+ per agent).
- **Migrations:** agents branch from the same parent and set `down_revision` to the current head; the lead re-chains at merge (edit `down_revision` / `Revises:` so `alembic heads` shows one head). Current chain on main: 0001→0002→0003→0004→0013→0010→0011→0014→0012→0015→0020→0021→0022→0023→0024→0025→0026→0031. Build 1 adds 0040–0043.
- **Security flags:** twice the harness flagged an agent ("Security Test Removal", "Security Weaken"). Each time the lead audited the branch (no tests deleted/skipped, safety SQL intact; only a downgrade-only in-transaction FORCE RLS toggle in migrations 0023/0025/0026 — acceptable, documented). Keep auditing any flagged branch before merging.

## 7. Merge procedure (lead)

```bash
git worktree add ../eximflow-wt/merge-<n> -b merge/<n> main   # or from the last merge branch
git merge --no-edit feat/<x>      # one branch at a time
```
Conflict patterns and how they were resolved:
- Additive conflicts (routers, `models/__init__.py`, `copy.py`, `constants.py`, deps imports, README, `.env.example`, pyproject deps): keep both sides, then `ruff check --fix` (dedupes imports, sorts `__all__`) and `ruff format`. A small union helper was used (keeps HEAD then theirs per conflict block); **check by hand** where a hunk starts after a shared decorator (`@cached_property` — add it for the second method) or ends inside an open call (add the closing `)`), and never blindly for class bodies.
- `app/ai/router/tasks.yaml`: merge structurally (load both YAMLs, append only new task blocks / model flags as text), never line-union.
- `uv.lock`: take either side then `uv lock`.
- Semantic clashes seen before: two timer dispatchers (fixed: the dispatcher claims only kinds it has handlers for), two outbox action mechanisms (external `actions` senders vs internal `ActionHandlerRegistry` → both kept as `actions` / `internal_actions`), duplicate `get_ai_router` (keep one: FastAPI binds `Depends` to the function object), approval CHECK constraints listing action types (keep the migration list equal to `ActionType` + `NEVER_AUTOMATIC`).
- Shared test files edited by many agents: `tests/integration/shipments/test_cutoff_reminders.py` (registry kinds set = union of all timer kinds).
- After each merge: `alembic heads` (one), `ruff check`, `ruff format --check`, `mypy` (strict), `lint-imports`, hermetic `pytest --ignore=tests/integration`; after the last merge of a wave: full `EXIMFLOW_REQUIRE_DOCKER=1 make check`, then `git merge --ff-only` into main and `git push origin main`.

## 8. Open items and owner decisions pending

- **Paid services to switch on (owner approval):** Terminal49 (tracking, per container), Composio (email/WhatsApp), LLM provider keys (real-model evals for M3/M2/M7 need two model families), Google embeddings (`gemini-embedding-2`, 768 dims).
- **Proposed ADRs awaiting approval:** 0069 (AWS deployment per cell, Terraform skeletons in `deploy/`, release workflow disabled until `RELEASE_ENABLED`), 0070 (self-hosted Langfuse).
- **Licences/legal:** UN/LOCODE and ISO 3166/4217 redistribution via a public API (ADR 0018 fallback: put reference endpoints behind auth); retention periods (IN 8 years, default 7 — ADR 0068) need legal review.
- **TODO(verify) clusters:** Composio action argument shapes (Gmail/Outlook attachments, WhatsApp media, connection-expiry events), Jev pricing/errors, non-Claude tool use for Purser, Terminal49/DCSA details, AWS KMS adapter, MT707 field list, 9 country-pack format details (`docs/reference/country-packs.md`), RBI realisation period and e-BRC field list (IN pack).
- **Known gaps:** decision approvals without handlers (`change_buyer_commitment`, `move_money`) still fail with `no_handler` (by design they need manual action — add explicit manual handlers/screens); LiveStream connect p95 490 ms on the loaded laptop (recheck on staging); terraform not validated; full-scale load (500 tenants) needs staging; Tally bridge + Zoho not built (Build 3).

## 9. References

- UI prototype (16 screens, design tokens, wording rules): https://claude.ai/artifact/NheLiyef5LrDcJPEYKKR4V
- Repo: https://github.com/kushalninjatech/eximflow-backend (SSH `git@github.com:kushalninjatech/eximflow-backend.git`)
- Rules: `CLAUDE.md` (hard rules), `docs/AGENT_BRIEF.md`, `docs/BUILD_PROMPT.md` (+ amendments), `docs/adr/0001–0081`
- Product: `docs/product/{SCREEN_INVENTORY,API_PLAN,SCOPE_OF_WORK,CORE_PRODUCT_CHECKLIST}.md`, `docs/product/research/{domain-lifecycle-and-entities,competitor-landscape,audit-backend-2026-12-01,audit-frontend-2026-12-01}.md`
- Plans/evidence: `docs/plans/*.md`
- Reference data: `docs/reference/{schema_v0.sql,DATA_SOURCES.md,country-packs.md}`
- Operations: `docs/runbooks/*.md`, `docs/security/ASVS-L2.md`, `deploy/` (proposed), `loadtests/`, `Dockerfile`, `docker-compose.yml` (profiles: default stack, `app`)
- Demo: `uv run python -m app.seed demo`, `uv run python scripts/demo_walkthrough.py`
- Evals: `evals/synth`, `evals/suites/*` (`uv run pytest evals -m eval` needs real keys)
- Style reference: apollo-backend (`app/` layering, `clients/<x>/{base,<vendor>,fake,factory}.py`)
