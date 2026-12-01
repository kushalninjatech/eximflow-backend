# G1 · screening — sanctions and denied-party screening

*Engineer `screening`, wave G1. Branch `feat/screening` from main 2519e5c (head migration 0057).
Spec: GLOBAL_PLAN §5.5 and §6 G1 row `screening`; Build Map rows 115 (screening log) and 181
(sanctions list provider). ADRs 0234 (lists and matching) and 0235 (screenings, holds, decisions,
re-screening). Migration 0143 (down 0057).*

## Scope

1. **List sources** behind a port (`app/clients/screening_lists/`, ADR 0004): US Consolidated
   Screening List (JSON), UK Sanctions List (XML), UN Security Council Consolidated List (XML), EU
   Financial Sanctions Files 1.1 (XML, token), Canada SEMA/JVCFOA (XML), Australia DFAT (XLSX),
   Switzerland SECO (XML), and a fake. `fetch` (network, workers only) is separate from `parse`
   (pure, tested from recorded synthetic fixtures). Each URL, format and licence verified on the
   publisher's site on 2026-12-01/02 (ADR 0234 has the table).
2. **Global list tables** (reference data, no tenant): `screening_list_versions`,
   `screening_list_entries`, `screening_list_names`. Ingestion is idempotent (content hash of the
   parsed list) and versioned; the current version flips atomically; superseded entries are purged
   (results keep a snapshot of what matched).
3. **Deterministic matcher** (`app/services/screening/`): Unicode NFKC + transliteration
   (`anyascii`), case folding, punctuation and initials, legal-form suffixes, particles, generic
   business words down-weighted, token similarity (Jaro-Winkler + a consonant skeleton for
   transliteration variants), word-order free, containment rule, thresholds. No model anywhere.
4. **Tenant records**: `screenings` (one run for one party: names, lists and versions, trigger,
   context) and `screening_matches` (list, version, entry, score, decision). RLS on both.
5. **Triggers**: party create/change/restore (in-transaction event hook), a list update (timer per
   tenant, re-screens every live party not yet screened against the current versions, in
   batches), by hand (`POST /parties/{id}/screenings`), and the holds below.
6. **Holds**: confirming a sales order, finalising a document (by hand or through Approvals) or
   finalising an invoice answer 409 `screening_unresolved` while a party of the record has an
   undecided or confirmed match. Owner or finance clears (false positive) or confirms (the hold
   stays) with a reason (`screening:decide`); only an owner authorises a confirmed match with a
   licence or legal basis (`screening:authorise`). Audited; nothing is auto-rejected or reported.
   A screening the hold makes on the spot is committed apart and named in the 409.
7. **API** (ADR 0081, screens PTY-10 and SCR-01): `GET /screening-lists`, `GET /screenings`,
   `GET /screenings/{id}`, `GET/POST /parties/{id}/screenings`,
   `POST /screening-matches/{id}/decide`.
8. **Public interface for sign-up screening** (B3B): `NameScreener.screen_names(...)` screens
   names against the current lists without a tenant and without storing anything.

## Not in scope

AI explanation of a match (later, behind a switch), contacts/individuals of a party, jurisdiction
screening (B3B owns sanctioned jurisdictions), Japan METI End User List (export controls, G2),
OpenSanctions (owner decision 6), notifications for new hits (rules table belongs to notifications).

## Acceptance (AI off)

- A party near-matching a synthetic listed entity blocks sales-order confirmation with 409
  `screening_unresolved` until an owner (or finance) clears the match with a reason; then the
  order confirms.
- A list update re-screens every live party (archived ones are skipped) and each result names the
  list and its version.
- Finalising a shipment's document is refused the same way while a shipment party has an
  undecided match.
- Matcher unit tests (transliteration, word order, punctuation, company suffixes, false-positive
  guards); ingestion tests per adapter from fixtures (idempotent, versioned); Docker integration
  incl. RLS isolation, permissions and audit.

## Evidence

| Acceptance item | Test |
|---|---|
| A confirmed match keeps holding; finance can't authorise (403); no reference (422); an owner's authorisation releases | `…::test_a_confirmed_match_keeps_the_hold_until_an_owner_authorises_the_trade` |
| An on-the-spot screening survives the 409 and is named in it | `…::test_the_hold_screens_a_party_that_was_never_screened` |
| The app role can't write list tables; ingestion writes as `eximflow_screening_lists` | `tests/integration/screening/test_list_privileges.py` |
| Near match blocks confirmation with 409 `screening_unresolved`; only owner/finance decide, with `If-Match` and a reason; then it confirms; audited | `tests/integration/screening/test_screening_api.py::test_near_match_holds_confirmation_until_an_owner_clears_it` |
| A list update re-screens every live party (archived skipped); decisions carry over only while the entry is unchanged; results name list and version | `…::test_a_list_update_rescreens_every_live_party`, `…::test_rescreening_runs_in_batches` |
| Document finalisation held by hand and through Approvals; invoice finalisation held | `tests/integration/screening/test_holds_and_isolation.py` |
| RLS isolation of `screenings` and `screening_matches`; list tables global | `…::test_screening_results_are_isolated_per_workspace`, `tests/integration/test_rls_all_tables.py` |
| Ingestion per adapter from fixtures: idempotent, versioned, purge | `tests/integration/screening/test_ingestion.py` |
| Adapters read each publisher's format; hostile XML refused | `tests/clients/screening_lists/test_adapters.py` |
| Matcher: transliteration, word order, punctuation, suffixes, false-positive guards | `tests/services/screening/test_matcher.py`, `test_names.py` |
