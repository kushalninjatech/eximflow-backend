# C0 · Access and company setup

Screens: ACC-03/05, ONB-01/02/03, SH-07, SET-02/03/04/06/07/08/10/17, PTY-01/03a/03d/03e/06/07.
Decisions: ADR 0077 (roles, invitations, approval limits; amendment A1: workspace data-rights
paths), 0078 (company profile, registrations, payment terms), 0079 (bank accounts: encryption,
masking, verification). Migration `0042`. Paths follow ADR 0081 (plural kebab-case collections,
`{<singular>_id}` parameters, actions as `POST …/{id}/<verb>`).

## Built

- Me: `PATCH /me`, `PUT /me/signature`, `GET /me/workspaces`.
- Members: `GET/POST /workspace/invitations`, `DELETE /workspace/invitations/{invitation_id}`
  (outbox → `OrganizationDirectory` → Clerk; an expired or undeliverable invitation can be sent
  again; `?status=` filters on the shown status), `PATCH/DELETE /workspace/members/{member_id}`,
  `GET /roles`, `GET/PUT /settings/approval-limits`.
- Workspace data rights (renamed, ADR 0081): `POST /workspace/exports`,
  `POST/GET/DELETE /workspace/deletion-request`, `GET /workspace/data-requests[/{data_request_id}]`.
- Company: `PATCH /workspace` (legal/trade name, address, signatories), `GET /workspace/brand`,
  `PUT /workspace/logo`, `PUT /workspace/letterhead`; compose prints them.
- Registrations: `GET /registration-types`, `GET/POST /registrations`,
  `GET/PATCH/DELETE /registrations/{registration_id}`; reminders 60/30/7/0 days before expiry.
- Bank: `GET/POST /bank-accounts`, `GET/PATCH/DELETE /bank-accounts/{bank_account_id}`;
  `GET/POST /parties/{party_id}/bank-accounts`, `GET/PATCH/DELETE …/{bank_account_id}`,
  `POST …/{bank_account_id}/verify`. Idempotent creates keep only the record id under the key.
- Parties: tax ids by pack, default Incoterm/place/payment term, `group_by` board,
  `GET /parties/{party_id}/summary`.
- Payment terms: `GET/POST /payment-terms`, `GET/PATCH/DELETE /payment-terms/{payment_term_id}`
  (archive refused with ADR 0074's `has_dependents` while parties default to it); snapshots on
  quotations and sales orders.

## Acceptance (tests)

`tests/integration/access/` (invitations with the fake directory, re-invite after expiry/failure,
last owner, permission matrix, pack validation IN + DE, frozen-clock reminders, ciphertext at rest,
masking per role, second-person verification + approvals, summary on seeded data, payment-term
snapshots, RLS on every new table, the HTTP contract of every versioned record: idempotent replay,
`If-Match` 428/412, 404 across workspaces), `tests/integration/data_rights/` (exports and the
deletion-request resource), `tests/integration/compose/test_company_setup_wiring.py`, and the
unit tests `tests/api/test_access_endpoints.py` (exact paths, removed paths),
`test_idempotency_service.py`, `*access*`, `test_registrations.py`, `test_auth_directory.py`.

## Not in C0

Custom roles (P1), locations (P1), the QUO-07 margin-approval request (C1: a quotation below the
floor is refused for now), billing (provider not chosen).
