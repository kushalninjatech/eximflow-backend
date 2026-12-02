# 0119 · Party tax-id statuses, onboarding progress, two-factor policy and SSO

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0011 (check-digit statuses), 0012 (packs), 0078 §5 (party tax ids), 0009 §2 (token
  → tenant), 0037 (Clerk), 0065 (problem+json)

## 1. Party tax ids: a status per id, field errors, backfill by flagging

Every pack on main already declares, per tax-id type, a validator and how much its check digit
means (`ChecksumStatus`: verified / unofficial / none). `app/packs/tax_id_check.py` turns that into
one assessment per id, used by writes, reads and the backfill:

| Status | Meaning |
|---|---|
| `verified` | The pack's validator passed, including a published check digit (GSTIN, USCC, TH TIN, JP corporate number, ZA income tax, MA ICE, EU VAT per member state) |
| `format_checked` | Passed, but the scheme has no public check digit (IEC, PAN, TRN, EIN, BIN/e-TIN, KRA PIN, NG Tax ID, EG TRN, EORI) or only an unofficial one (BN, RFC, MST, NPWP, BRN, ZA VAT; a mismatch is a warning in `issue`) |
| `unverified` | Nothing could check it: untyped `TAX`/`OTHER`, or a country whose pack knows no tax ids (`_global`: the explicit "unknown" rule; e.g. BR, GB, AU) — kept as written, never refused |
| `invalid` | Fails its pack's validator. Writes refuse it; stored ids are flagged |

- **Writes**: `POST/PATCH /parties` with any invalid id answer 422 problem+json with one
  `errors[]` entry per refused id (`loc: ["body","tax_ids",n,"value"|"type"]`, copy from
  `copy.COMPANY`, `type` = the validation code). `AppError` gained `errors=` for this, rendered like
  request-validation errors, so clients handle one shape. `details.code` stays
  `tax_id_invalid` / `tax_id_type_unknown` for the first refused id (compatibility).
- **Reads** compute the status on every read (`PartyRead.tax_ids[].status/check/name/issue`): pure,
  cheap, and always the pack's current verdict, so ids stored before validation show up flagged.
- **Stored status** (`{"type","value","status"}` in `parties.tax_ids`) is written on create/update
  and by `scripts/recheck_tax_ids.py` (the backfill), and serves `GET /parties?tax_id_status=`.
  The recheck locks each batch, never changes a type or value, leaves the party's version (ETag)
  alone, audits each changed party and emits `party.tax_ids_flagged`. Run it after a deploy that
  changes a pack's tax-id rules. An old invalid id never blocks unrelated edits; changing the ids
  or the country re-validates them.

Rejected: rejecting stored invalid ids at migration time (destroys data people rely on); storing
only (stale when a pack changes) or computing only (no filter for review).

## 2. Onboarding progress

`GET /onboarding`, `POST /onboarding/steps/{step}/complete|skip` (ONB-01..07). Steps, in order:
company, registrations, bank, team, data_import, channels, trade_lanes. **A step is done when its
data exists**, wherever it was entered (wizard, settings, import, API), computed in one query:
company = legal name + registered address (line 1, city) + a real country and currency (not the
webhook's `ZZ`/`XXX`); registrations, bank accounts and rule packs = at least one live record;
team = another active member or an open/accepted invitation; data import = a completed import, or
at least one party and one product; channels = an active email/WhatsApp connection. What can't be
computed is stored in `onboarding_steps` (tenant RLS): a person's `skipped` (optional steps only;
company is required → 409 `onboarding_step_required`) or `completed` (the wizard's continue, which
needs the data: 409 `onboarding_step_incomplete` with `missing` codes). Data wins over marks: a
skipped step whose data appears is done; a completed step whose data was archived is pending again.
`finished` = every step done or skipped. Reading: any member; marking: `settings:manage`. Marks are
audited and emit `onboarding.step_completed|skipped`. No AI is involved.

## 3. Two-factor sign-in policy

`tenants.require_two_factor` (owners/admins via `PUT /workspace/security`, SET-15; also in
`GET /workspace`). Enforced in `AuthService.resolve` on **every request**, after the membership
check (non-members learn nothing): without a second factor verified in the session → 403
problem+json `details.code = "two_factor_required"`. Turning it on needs a second factor in the
caller's own session (409 `two_factor_enable_first`), so nobody locks the workspace out by mistake.

Session claims (checked against clerk.com/docs/guides/sessions/session-tokens on 2026-12-02): Clerk
session tokens v2 carry `fva`, "factor verification age", two integers = minutes since the first
and the second factor were last verified; the second is `-1` when no second factor was verified.
`Principal.second_factor_verified = fva[1] >= 0` (age kept in `second_factor_age_minutes`). Other
OIDC providers: `amr` containing `mfa` (RFC 8176). Enrolment, re-verification and session
management stay in Clerk's components (the frontend sends people there on `two_factor_required`).
The fake provider accepts `fake:<org>:<subject>:mfa`. A maximum second-factor age (forced
re-verification) is not offered yet; `fva` carries what it would need.

## 4. SSO

Configuration only, no API: Clerk **enterprise connections** (SAML or OIDC) are created in the
Clerk Dashboard and attached to the workspace's organization; Clerk adds people who sign in
through it to the organization (just-in-time), which reaches us as `organizationMembership.created`
(ADR 0037/0077: the role of their open invitation, else viewer). `docs/runbooks/sso-and-two-factor.md`
has the steps. TODO(verify): how `fva` reports a sign-in through an enterprise connection (the
identity provider's own MFA is invisible to Clerk) — until verified, a workspace on SSO enforces
MFA at its identity provider and leaves `require_two_factor` off, or its members also enrol a
Clerk second factor.

## Consequences

- Every party response now carries a status per tax id; clients compare `type`/`value` as before.
- The problem schema's `errors` documents business-rule field errors too.
- A workspace that requires two-factor sign-in costs nothing extra per request (the flag is read
  with the tenant row the request already loads).
