# 0120 · Sign-up screening of restricted jurisdictions; dev-only seeded workspaces

- Status: accepted (the jurisdiction list needs the owner's legal review, see §2)
- Date: 2026-12-02
- Extends: ADR 0003 (packs, `_global`), 0009 §1 (global tables), 0037 (Clerk webhooks), 0064
  (demo workspaces)

## 1. What is screened

Our *customer's* jurisdiction — the workspace — at sign-up and whenever its country or registered
address changes. (Screening the parties a customer trades with is the P1 screening log.) The data
is `app/packs/_global/sanctions.py`: dated (`LIST_VERSION = 2026-12-02`), each entry with its
measure in words and primary sources, matched by ISO country and, for regions, by ISO 3166-2 code
or region/city name in the registered address.

## 2. The list (2026-12-02)

| Jurisdiction | Action | Basis (sources in code) |
|---|---|---|
| Cuba, Iran, North Korea | refuse | OFAC comprehensive programmes (OFAC FAQ 10, revised 26 Oct 2026) |
| Crimea (UA-43), Sevastopol (UA-40) | refuse | EO 13685; EU Reg 692/2014 |
| Russia | refuse | Not comprehensive, but our service itself is prohibited there: EU Reg 833/2014 art. 5n(2b) (enterprise-management software, inserted by Reg 2023/2878) and the OFAC determination of 12 June 2024 under EO 14071 (IT support and cloud services for such software, in force 12 Sep 2024) |
| Donetsk (UA-14), Luhansk (UA-09) | review | The so-called DNR/LNR regions are comprehensively sanctioned (EO 14065), but their boundary isn't the oblast's |
| Kherson (UA-65), Zaporizhzhia (UA-23) | review | EU Reg 2022/263 (non-government-controlled areas); TODO(verify) current scope |
| Belarus | review | EU Reg 765/2006; TODO(verify) whether it reaches software as a service |

Syria is not listed: EO 14312 revoked the programme from 1 July 2025 and OFAC FAQ 10 no longer
lists it. Refusing Russia goes beyond "comprehensively sanctioned" on purpose (safer for the
company: the service itself is prohibited for EU and US persons and our vendors); the owner can
move it to `review` with legal advice. **The list must be reviewed by counsel before production.**

## 3. Behaviour

- **New workspace** (`ProvisioningService`: sign-up, seed, dev workspaces; the Clerk
  `organization.created` webhook from the organization's `public_metadata.country`): a *refuse*
  match is never created — 403 problem+json `jurisdiction_restricted` (`jurisdiction`,
  `list_version`) to direct callers; the webhook acknowledges (no Svix retry loop) and creates
  nothing. A *review* match is created and flagged.
- **Tokens of a refused organization** get 403 `workspace_refused` (a clear reason instead of
  "isn't set up yet").
- **Profile changes** (`PATCH /workspace` country or registered address): *refuse* → 403 and the
  workspace is flagged (the attempt is a signal); *review* → the change goes through, flagged.
- **Existing workspaces** are flagged, never deleted or suspended: migration 0061 flags those whose
  country was on the list that day (frozen in the migration); the daily beat
  `eximflow.maintenance.rescreen` applies later list changes and region matches. A flag is never
  cleared automatically; a person reviews (`docs/runbooks/sanctions-review.md`) and may suspend,
  or set `cleared` (re-screens then skip that jurisdiction; a different match flags again).
- **Evidence**: `signup_screenings`, a *global* append-only table (a refused workspace has no
  tenant; the app role may only SELECT/INSERT; the column is `workspace_id`, not `tenant_id`), plus
  an audit entry in the workspace when one exists. Flags are not shown to the workspace or in its
  activity feed. Each write commits on its own, so a refusal is recorded although its request fails.

## 4. Limits

Country metadata at sign-up is self-declared; the registered address is checked when entered. No
IP geolocation (would block travellers and VPN users and is not a legal test). Owner names and
emails are not stored in the log (data minimisation): organization id, workspace name, country,
region.

## 5. `POST /dev/workspaces` (development and test only)

Parallel frontend end-to-end suites each create their own workspace instead of sharing one:
`{seed: empty|demo, country, base_currency?, name?, timezone}` → the tenant id, the fake auth
organization and, for each of the seven roles, a user with a fake bearer token (plain and `:mfa`).
`demo` adds the synthetic parties and products of `app/seed/demo_data.py` and the starter document
rules, through the same services as requests (audit and events included). Provisioning goes through
`ProvisioningService`, so screening applies. **Locks**: the dependency answers 404 problem+json
(before reading the body) unless `APP_ENV` allows fakes (development, test) *and* `AUTH_PROVIDER` is
`fake` (the tokens would be useless otherwise); the service refuses to start otherwise too. No
bearer token is needed: it is the bootstrap for test suites. The route is in the OpenAPI document
(tag `dev`) so clients get its types; it has no screen.
