# 0250 · The owner's decisions of 1–3 December 2026

- Status: Accepted
- Date: 2026-12-03
- Decided by: the owner
- Recorded by: ticket #170 (epic E01, #2). Issue numbers in this ADR are in
  `kushalninjatech/eximflow-backend`.
- Overrides: every planning document that disagrees with a decision below (the full list is in
  each decision and in Consequences). Where this ADR and an older document differ, this ADR wins
  until the document is updated.
- Related: ADR 0003 (global scope), 0069 (AWS cells, proposed), 0070 (Langfuse, proposed),
  0080 (AI switches and manual twins), 0127 (VERIFY register), 0210 (agentic architecture,
  proposed), 0212 (shadow mode and accuracy), 0214 (AI usage meters), 0230 (pack framework v2)
- Open decisions: [DECISIONS.md](../product/DECISIONS.md) lists every decision still waiting on
  the owner, with options and a recommendation.

## Context

Between 1 and 3 December 2026 the owner made the decisions below in conversation. They lived only
in chat and in session notes. The planning documents were written before some of them and still
say the opposite: an audit of the planning docs on 2 December 2026 found 21 contradictions (for
example "India first" in the handoff, "core first, AI second" in the core checklist, "AI
milestones paused until C3" in the scope of work, six Deep packs in the global plan, and Paddle
as merchant of record at launch in the build and global plans). Engineers build from whichever
document they read first, so the same question gets different answers.

This ADR is the single record of those decisions. Epic E01 (#2) updates each planning document to
match it (Consequences); until then, this ADR overrides them. Nothing here is re-argued: each
decision is written as the owner made it, with the date, what it overrides and the sections it
supersedes.

## Decision

### 1. Global from day one (2026-12-01)

EximFlow takes customers anywhere from launch: exporters, importers and merchant traders in any
country, both trade directions. India is one country pack among many, not "the market" or "phase
one".

- **Overrides:** every "India first" or "exports first" statement.
- **Supersedes:**
  - [HANDOFF.md](../HANDOFF.md) §1 "What EximFlow is" ("worldwide (India first)").
  - [BUILD_PROMPT.md](../BUILD_PROMPT.md) §1.1 "Exports first" (already overridden by ADR 0003).
  - [CORE_PRODUCT_CHECKLIST.md](../product/CORE_PRODUCT_CHECKLIST.md) §4.12 heading "(India pack
    first)" and §5 phase C6 "India post-shipment" as a core phase.
  - [SCOPE_OF_WORK.md](../product/SCOPE_OF_WORK.md) §8 phase C6 "India post-shipment" and the
    exit checks written in INR.
- Already consistent: ADR 0003, CORE_PRODUCT_CHECKLIST §8 D1 and
  [GLOBAL_PLAN.md](../product/GLOBAL_PLAN.md) §1.

### 2. Every major trading country is a Deep pack (2026-12-02 and 2026-12-03)

These packs are Deep from day one:

| Region | Packs |
|---|---|
| East Asia | **Hong Kong (owner priority)**, China, Japan, South Korea, Taiwan |
| South-East Asia | Singapore, Thailand, Vietnam, Malaysia, Indonesia, Philippines |
| South Asia | India (completed to Deep), Bangladesh, Sri Lanka |
| Middle East | United Arab Emirates, Saudi Arabia, Turkey |
| Europe | European Union (27 member states), United Kingdom, Switzerland |
| Americas | United States, Canada, Mexico, Brazil |
| Africa and Oceania | South Africa, Australia |

- **Hong Kong is its own pack**, not part of a combined `pack-cn-hk` unit of work.
- **Deep** means the 13-step AI-off acceptance test passes with that country as the home country
  (the definition in [GLOBAL_PLAN.md](../product/GLOBAL_PLAN.md) §2 "How each depth is
  accepted"; the test itself is CORE_PRODUCT_CHECKLIST §6, moving to `ACCEPTANCE_SPEC.md` in #209).
- **Regulatory facts stay unverified** (`verified=False`, or `to_verify` in pack provenance) until a
  qualified person signs them off (decision 9).
- **Overrides:** the day-1 tiering of 6 Deep, 21 Standard and Basic for the rest.
- **Supersedes:**
  - [GLOBAL_PLAN.md](../product/GLOBAL_PLAN.md) §3 (Deep 6 packs; Standard; Basic for TW and PH;
    the upgrade path after launch), §6 G2 and G3 (which packs are Deep, the `pack-cn-hk` row) and
    §8 decision 1.
  - [BUILD_PLAN.md](../product/BUILD_PLAN.md) §5 "Global waves (G1–G5)" ("Deep packs IN, EU, US,
    GB, AE, SG; 21 Standard packs").
  - ADR 0230 §2's per-tier loading rule names IN, EU and US as the Deep packs of that wave. The
    rule now applies to every pack listed above; ADR 0230 itself is not edited.
- Countries not in the table (for example KE, NG, EG, MA, PK, NZ) keep the tier GLOBAL_PLAN §3
  gives them until the owner decides otherwise (open item D-GLB-10 in
  [DECISIONS.md](../product/DECISIONS.md)).

### 3. All agentic AI is built from day one, alongside the core (2026-12-02)

Every agentic feature (waves AG1–AG6, items N1–N20 in
[AI-agentic.md](../plans/AI-agentic.md)) is built in parallel with the core, not after it.

- Every AI action keeps a **manual twin** ([CLAUDE.md](../../CLAUDE.md) hard rule 12, ADR 0080):
  a person can do the same thing by hand on the same screens with AI off.
- AI reaches customers **only through shadow mode first**. A job is switched on when its measured
  accuracy passes its gate ([evals/gates.yaml](../../evals/gates.yaml), ADR 0212).
- **Overrides:** "core first, AI second".
- **Supersedes:**
  - [CORE_PRODUCT_CHECKLIST.md](../product/CORE_PRODUCT_CHECKLIST.md): the title ("what to build
    before AI"), §1 "What changes" item 2 ("Core first, AI second"), §5 heading "(core first)",
    and §7 "Where AI goes back in" (the "Only after" column).
  - [SCOPE_OF_WORK.md](../product/SCOPE_OF_WORK.md) §10 "AI milestones paused until C3".
- Already consistent: ADR 0080 (replaced CORE_PRODUCT_CHECKLIST §8 D6), ADR 0210 (owner direction
  of 2 December) and BUILD_PLAN §5 "AI waves (AG1–AG6)".

### 4. Build all 215 Build Map rows, plus N1–N20 and the global G items (2026-12-02)

Every Build Map row is built, and so are the agentic items (N1–N20) and the global items (G1–G5).
Nothing is dropped; plans only order the work.

- **Overrides:** any "not planned yet" or "later, maybe" reading of a Build Map row as out of scope.
- **Supersedes:** [BUILD_PLAN.md](../product/BUILD_PLAN.md) appendix rows marked "not planned
  yet" (they get a wave and an epic); [SCOPE_OF_WORK.md](../product/SCOPE_OF_WORK.md) §5 "Out of
  scope for v1" where it lists a Build Map capability (live carrier tracking, booking APIs, other
  UI languages, the mobile app): it can order such a row after v1, not drop it.

### 5. Work is ticket-driven (2026-12-03)

Work is planned and done as GitHub Issues in `eximflow-backend` and `eximflow-frontend`, written to
the ticket standard (`TICKET_STANDARD.md`, backend copy canonical), and tracked on GitHub
Projects. The epics are E01–E14 (#2–#15, plus #298 for Asia-Pacific packs). The roadmap index is
#351.

- **Overrides:** milestone-by-milestone work from plan files as the way work is assigned.
- **Supersedes:**
  - [CLAUDE.md](../../CLAUDE.md) "Working agreement" ("Work milestone by milestone
    (`docs/BUILD_PROMPT.md` §16). Start each with a short plan in `docs/plans/Mxx.md`").
  - [HANDOFF.md](../HANDOFF.md) "Resume order" and §6 "How the work is organised".
  - [BUILD_PLAN.md](../product/BUILD_PLAN.md) §8 "How each wave runs" (waves become epics and
    ticket waves).

### 6. Git flow (2026-12-03)

One branch per ticket, `t/<issue>-<slug>`, cut from `dev` → pull request → review → merge to `dev`
→ promote to `stage` → promote to `main` (production). Branches are not deleted unless the owner
asks.

- **Overrides:** feature branches from `main`, the `merge/build-*` integration branches and
  fast-forwarding `main` at the end of each wave.
- **Supersedes:** [BUILD_PLAN.md](../product/BUILD_PLAN.md) §8 ("One worktree and branch per
  [engineer], from `main`"; "a fast-forward of `main` and a push"); [HANDOFF.md](../HANDOFF.md)
  status sections and §6; [CLAUDE.md](../../CLAUDE.md) "Working agreement".

### 7. Cloud and hosting are parked (2026-12-02)

The owner's words: "we'll discuss later". ADR 0069 (AWS cells) stays proposed, and so does ADR
0070 (self-hosted Langfuse). No infrastructure tickets are written or started until the owner
reopens the topic. Code keeps its ports and fakes, so nothing waits on hosting except going live.

- **Overrides:** "approve staging first, then five launch cells".
- **Supersedes:**
  - [BUILD_PLAN.md](../product/BUILD_PLAN.md) §4 stage 2 ("Staging (ADR 0069)") and stage 4
    ("launch cells (G5)"), and §9 row 1.
  - [GLOBAL_PLAN.md](../product/GLOBAL_PLAN.md) §5.8 "At launch" and §8 decision 2 (they become
    design notes, not a launch commitment), and §6 G5 "Launch cells".
- Tickets that need cloud accounts (#85 SES mailer, #87 KMS key encryption) stay at their fake
  adapters until the owner reopens the topic.

### 8. Billing is provider-agnostic (2026-12-02)

- Plans have a fixed monthly price.
- The payment provider (Stripe, Razorpay or Paddle) is chosen later. The code works through the
  `BillingProvider` port with a fake (E13, #14), and each provider is one adapter (#303, #304,
  #305).
- EximFlow's own invoices carry **Indian GST for Indian customers**, and **zero-rated
  export-of-services treatment with reverse-charge wording for foreign business customers**. Both
  are to be confirmed with the owner's chartered accountant (CA) before the first paid invoice.
- **Overrides:** "a merchant of record (Paddle) at launch". A merchant of record stays an option.
- **Supersedes:** [BUILD_PLAN.md](../product/BUILD_PLAN.md) §9 row 2;
  [GLOBAL_PLAN.md](../product/GLOBAL_PLAN.md) §1 table row "Billing", §5.10 "Recommendation: a
  merchant of record such as Paddle" and §8 decision 4.

### 9. Only a qualified person marks a regulatory fact verified (2026-12-03)

*Proposed by the orchestrator (TICKET_STANDARD §10) and in effect for all tickets; the owner has not yet confirmed it explicitly — confirmation is tracked with open item D-REG-3.*

Facts about a country's law (deadlines, rates, document names, ID formats, filing rules) are
signed off only by a qualified expert (customs broker, tax adviser, banker or lawyer, per
[VERIFY.md](../reference/VERIFY.md)). No AI model, automation or AI coding session marks a fact
verified or signed off, and the orchestrator never flips `verified`.

- A fact's provenance may still record that it was read on a primary source (ADR 0230 §2); that
  is evidence for the expert, not a sign-off. How the two states are named in pack data is open
  item D-REG-3.
- **Already consistent:** `TICKET_STANDARD.md` §10 and ADR 0127.

### 10. Which model builds and reviews tickets (2026-12-03)

Claude Sonnet implements most tickets, and Claude Opus reviews them blind (a fresh context that
never saw the author's reasoning). Claude Opus implements tickets labelled `risk:high` (and those
labelled `model:opus`).

- **Already consistent:** `TICKET_STANDARD.md` §1 (Sonnet by default, Opus for `model:opus`), §8
  (fresh-context review) and §9 (labels).
- **Enforced mechanically (2026-12-05):** `.claude/agents/` pins the model per role: `builder` (Sonnet),
  `builder-opus` (Opus, `risk:high`/`model:opus`), `reviewer` (Opus, blind), `mech` and `Explore` (Haiku).
  Trials compare cumulative tokens from `scripts/agent_usage.py`, not final context.

## Consequences

**Every other E01 ticket links this ADR** instead of restating the decisions, and removes the
contradicting text from the document it owns:

| Document | Decisions it must reflect | Ticket |
|---|---|---|
| `docs/product/SCOPE_OF_WORK.md` | 1, 2, 3, 4, 5 | #178 |
| `docs/product/CORE_PRODUCT_CHECKLIST.md` | 1, 3 (core and AI together; acceptance test moves to the global spec) | #184 |
| `docs/product/BUILD_PLAN.md` | 2, 4, 5, 6, 7, 8 (re-baselined to `dev`, waves mapped to epics) | #188 |
| `docs/product/GLOBAL_PLAN.md` | 2, 7, 8 (every major country Deep, Hong Kong its own pack, cells parked, billing provider-agnostic) | #208 |
| `docs/product/ACCEPTANCE_SPEC.md` (new) | 2 (the 13 steps for any home country, plus import and Hong Kong merchant-trade variants) | #209 |
| Capability register, part 1 (215 Build Map rows) | 4 | #225 |
| Capability register, part 2 (N1–N20, G items, new screens) | 3, 4 | #226 |
| `docs/HANDOFF.md`, `CLAUDE.md`, `docs/BUILD_PROMPT.md` | 1, 5, 6 | #227 |
| `docs/product/SCREEN_INVENTORY.md` | 1, 3 (screens for AI twins and global packs) | #228 |

Other consequences:

- **Open decisions live in one place:** [DECISIONS.md](../product/DECISIONS.md). A decision moves
  from its "Open" table to "Decided" only when the owner decides it, with the date and the ADR or
  ticket that records it.
- **Deep packs need experts.** With 26 Deep packs, expert review (a customs broker and an
  indirect-tax adviser per pack) is the critical path; who they are is open item D-GLB-8. Epics
  E07 (#8) and E07-APAC (#298) build the packs; #21 computes each pack's tier from its own data;
  #155 runs the acceptance test once per home country.
- **AI gates are code, not opinions.** A job is switched on per workspace only when
  `evals/gates.yaml` says its latest measured accuracy passes (ADR 0212); AI defaults to shadow
  outside development (#18, #23). The owner's open AI decisions are ADR 0210 §14, listed as D-AI-1
  to D-AI-12.
- **No infrastructure work** starts while decision 7 stands. ADR 0069 and 0070 keep status
  `proposed`; this ADR does not change them.
- **Billing ships provider-agnostic.** E13 (#14) builds plans, prices, entitlements and invoices
  behind the port; each provider adapter (#303–#305) waits for the owner's choice (D-BIL-1), and
  invoice tax rules (#224, #238) wait for the CA (D-BIL-2).
- **Verification rule.** Pack tickets cite official sources with access dates, keep every fact
  unverified, and add a VERIFY register entry; reviews reject a change that marks a regulatory fact
  verified without an expert's sign-off.
