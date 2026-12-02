# P1-W1 · masters-ext: locations, legal entities, merging parties, KYC files, credit limits

*Branch `feat/masters-ext`, migration `0070` (down `0057`), ADRs 0130–0132. Build Map rows 31, 32,
40, 41, 42 (BUILD_PLAN appendix). Screens: SET-05, SET-18 (new), PTY-03e, PTY-03i, PTY-09,
PTY-11, PTY-13 (new), SO-08.*

## Scope

| Build Map row | What ships | ADR |
|---|---|---|
| 31 Branches, plants and warehouses | `locations` (head office, branch, plant, warehouse, other) with address, time zone and their own registrations (the registrations model gains `location_id`, numbers still validated by the location's country pack); sales orders reference a ship-from and bill-from location, purchase orders a ship-to location | 0130 |
| 32 Multi-entity groups across countries | `legal_entities`: one workspace, several legal entities (profile, base currency, country pack, registrations, bank accounts, numbering). Every transactional header (requirements … invoices, payments, LCs, customs, bank submissions) carries `entity_id`, filled from its parent, the caller's chosen entity or the default entity by a database trigger. Members can be limited to entities (`membership_entities`), enforced by an ORM-level filter on every query and a write guard. Inter-company sale → purchase links; group summary without double counting | 0130 |
| 40 Merge duplicate parties | `GET /parties/{id}/merge-preview`, `POST /parties/{id}/merge`: field choices, every reference re-pointed in one transaction (discovered from the schema), conflicts resolved (primary contact, default address, duplicate buyer rules, price-list links), audit + `party_merges` + `parties.merged_into_id` redirect (search and lookup resolve former names), refused while verified bank accounts would move unless the caller asks for re-verification | 0131 |
| 41 KYC files with expiry | `party_kyc_documents` (typed: licences, registrations, bank letters…, number, issuer, dates, the file) with status valid/expiring/expired, party-level KYC status, reminder timers at 60/30/7/0 days that raise a task on the party and an `expiry_reminder` notification | 0131 |
| 42 Credit limits and exposure | `party_credit_limits` (internal / credit insurer, currency, validity, conditions), `GET /parties/{id}/exposure` (open orders + shipped-not-invoiced + unpaid invoices, in base currency, exact), confirming a sales order checks exposure and, when over a limit, holds the order for a credit approval (`sales_order_credit_holds`, role + approval-limit checked, four eyes); approving confirms the order | 0132 |

## Order of work

1. ADRs 0130–0132, this plan.
2. Models + migration 0070 (all new tables, `entity_id` columns + trigger + backfill, CHECK
   extensions from the live constraint).
3. Entity scoping plumbing: `TenantContext.entity_id/entity_scope`, `CurrentUser`, `X-Entity-Id`,
   `app.entity_id`, ORM loader criteria + write guard, numbering per entity.
4. Locations → entities (+ members, numbering, inter-company, group summary).
5. Credit limits, exposure, confirmation gate, credit approval.
6. KYC documents, timers, notifications.
7. Merge preview + merge.
8. AI-off acceptance e2e (two entities → inter-company sale/purchase → merge a duplicate buyer →
   KYC file expiring triggers a reminder → over-limit order waits for approval and passes).
9. API_PLAN rows, `make api-coverage`, full Docker gate.

## Acceptance checklist

- [x] RLS isolation for every new table (`tests/integration/masters/test_masters_db.py`: every
      new table isolated and rows can't be moved to another workspace; `test_rls_all_tables`).
- [x] Entity scoping: a member limited to one entity can't list, read, search, look up or create
      records of another; `X-Entity-Id` outside their entities is 403; archiving their entity
      never widens access (`test_entity_scoping.py`, ORM filter in `test_masters_db.py`).
- [x] Permission denials, `If-Match` 428/412, `Idempotency-Key` replay, archive 409s on every new
      resource (`test_entities_api.py`, `test_locations_api.py`, `test_credit_api.py`,
      `test_kyc_api.py`, `test_party_merge_api.py`, `tests/api/test_masters_endpoints.py`).
- [x] Merge re-points every reference (schema-discovered, `test_masters_rules.py`) in one
      transaction; former name found by search/lookup; bank re-verification rule.
- [x] KYC reminder timer → task on the party + notification; re-dated files re-schedule.
- [x] Over-limit confirmation → 202 + pending hold + notification; approval by a second person
      within their limit confirms; self-approval 403; rejection keeps the order unconfirmed.
- [x] Documents print and number by the record's entity (`compose/test_entity_documents.py`).
- [x] AI-off e2e (`tests/integration/e2e/test_masters_ext_acceptance.py`); `make
      api-coverage-check`; migration 0070 composes with other branches
      (`test_migration_0070.py`); full Docker gate (see the final report).
