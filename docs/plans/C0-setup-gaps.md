# C0 · Setup gaps (B3B)

Screens: PTY-01–03, ONB-01–07, SET-15, ACC-01. Decisions: ADR 0119 (party tax-id statuses,
onboarding progress, two-factor policy, SSO), ADR 0120 (sign-up screening, dev workspaces).
Migration `0061` (down `0057`).

## Built

- **Party tax ids** (`app/packs/tax_id_check.py`): every id assessed by the party's country pack —
  `verified` / `format_checked` / `unverified` / `invalid`, with `check`, `name` and `issue`, on
  every read. Invalid ids on create/update → 422 with one `errors[]` field error per id.
  `GET /parties?tax_id_status=`; backfill `scripts/recheck_tax_ids.py` (flags, never rejects).
  Every pack on main is covered: 13 non-EU packs' 21 types + EU VAT for 27 member states and XI +
  EORI; `_global` = explicit "unknown" rule (unverified). Unchanged pack facts and their open
  `TODO(verify)`s are in `docs/reference/country-packs.md`.
- **Onboarding**: `GET /onboarding`, `POST /onboarding/steps/{step}/complete|skip`.
- **Two-factor**: `GET/PUT /workspace/security`; enforced on every request from `fva` / `amr`.
  SSO: configuration only (`docs/runbooks/sso-and-two-factor.md`).
- **Screening**: dated list in `app/packs/_global/sanctions.py`; provisioning, the Clerk webhook and
  profile changes screened; `signup_screenings` log; daily re-screen; existing workspaces flagged by
  0061; `docs/runbooks/sanctions-review.md`.
- **Dev workspaces**: `POST /dev/workspaces` (404 unless development/test with fake auth).

## Acceptance (tests)

- Unit: `tests/packs/test_tax_id_check.py` (every pack and type, valid/bad check digit/bad
  format/unofficial warning, every EU member state), `tests/packs/test_sanctions.py`,
  `tests/services/test_access_helpers.py` (field errors), `tests/services/test_onboarding.py`,
  `tests/clients/test_oidc.py` (`fva`/`amr`), `tests/clients/test_fake_auth.py`,
  `tests/api/test_errors.py`, `tests/api/test_dev_workspaces.py` (404 in staging/production),
  `tests/workers/test_maintenance_tasks.py`.
- Integration (Docker): `tests/integration/access/test_party_tax_id_review.py` (statuses, 422,
  backfill flags + audit + isolation), `test_onboarding_api.py`, `test_two_factor_policy.py`,
  `test_screening.py`, `test_dev_workspaces_api.py`, `tests/integration/test_migration_0061.py`
  (backfill on a fresh database), RLS for `onboarding_steps` via `test_rls_all_tables.py`.
- AI-off acceptance: `tests/integration/e2e/test_setup_ai_off.py` — 2FA on, onboarding walked by
  hand with tax ids checked per party country, finished, no `ai_runs`, other workspace untouched.

## Open

- Owner/counsel review of the jurisdiction list (ADR 0120 §2); `TODO(verify)`: EU Reg 2022/263
  scope (Kherson/Zaporizhzhia), Belarus software services, `fva` for SSO sign-ins.
- A maximum second-factor age (forced re-verification) is not offered yet.
