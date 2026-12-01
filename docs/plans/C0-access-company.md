# C0 · Access and company setup

Screens: ACC-03/05, ONB-01/02/03, SET-02/03/04/06/07/08/10, PTY-01/03a/03d/03e/06/07.
Decisions: ADR 0077 (roles, invitations, approval limits), 0078 (company profile, registrations,
payment terms), 0079 (bank accounts: encryption, masking, verification). Migration `0042`.

## Built

- Me: `PATCH /me`, `PUT /me/signature`, `GET /me/workspaces`.
- Members: `GET/POST /workspace/invitations`, `DELETE /workspace/invitations/{id}` (outbox →
  `OrganizationDirectory` → Clerk), `DELETE /workspace/members/{id}`, `GET /roles`,
  `GET/PUT /settings/approval-limits`.
- Company: `PATCH /workspace` (legal/trade name, address, signatories), `GET /workspace/brand`,
  `PUT /workspace/logo`, `PUT /workspace/letterhead`; compose prints them.
- Registrations: `GET /registrations/types`, `GET/POST /registrations`,
  `GET/PATCH/DELETE /registrations/{id}`; reminders 60/30/7/0 days before expiry.
- Bank: `GET/POST /bank-accounts`, `GET/PATCH/DELETE /bank-accounts/{id}`;
  `GET/POST /parties/{id}/bank-accounts`, `GET/PATCH/DELETE …/{bank_id}`, `POST …/{bank_id}/verify`.
- Parties: tax ids by pack, default Incoterm/place/payment term, `group_by` board,
  `GET /parties/{id}/summary`.
- Payment terms: `GET/POST /payment-terms`, `GET/PATCH/DELETE /payment-terms/{id}`; snapshots on
  quotations and sales orders.

## Acceptance (tests)

`tests/integration/access/` (invitations with the fake directory, last owner, permission matrix,
pack validation IN + DE, frozen-clock reminders, ciphertext at rest, masking per role, second-person
verification + approvals, summary on seeded data, payment-term snapshots, RLS on every new table),
`tests/integration/compose/test_company_setup_wiring.py`, and the unit tests named `*access*`,
`test_registrations.py`, `test_auth_directory.py`.

## Not in C0

Custom roles (P1), locations (P1), the QUO-07 margin-approval request (C1: a quotation below the
floor is refused for now), billing (provider not chosen).
