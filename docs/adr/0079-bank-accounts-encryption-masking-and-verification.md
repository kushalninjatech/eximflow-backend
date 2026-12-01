# 0079 · Bank accounts: encryption, masking and second-person verification

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0067 (field encryption), 0026 (approvals); CLAUDE.md hard rules 2 and 3

## Decisions

1. **Encrypted at rest**: every identifying field of `company_bank_accounts` and
   `party_bank_accounts` (holder, bank name/address, account number, IBAN, SWIFT, routing code,
   intermediary bank/SWIFT, AD code) uses the ADR 0067 envelope encryption (ORM events, AAD = tenant
   + table + column). Currency, country, label, kind and verification state stay plaintext.
   `scripts/reencrypt_fields.py` covers both tables.
2. **Masked responses**: only `bank:reveal` (owner, finance) sees full numbers; everyone else gets
   `••••1234` plus `account_last4` and `masked: true`. Audit entries always carry masked values.
3. **Company accounts** (owner/finance write): kinds current/EEFC/savings/foreign currency; one
   default per currency (partial unique index); the first account of a currency becomes default.
4. **Party accounts** (`bank:write`) start `unverified`. `POST …/verify` (`bank:verify`) records
   method + note and is refused for whoever created the account or last changed its details (also a
   DB check: `verified_by <> details_changed_by`). Any change other than the default flag resets
   verification and restarts the cooling period (`BANK_CHANGE_COOLING_HOURS`, default 72 h).
5. **Approvals integration** (changing bank details and moving money are never automatic):
   - `change_bank_details` is now an internal action: approving it verifies the named account under
     the same second-person rule (`BankVerificationApplier`); verifying on the party screen settles
     its pending approvals.
   - a `move_money` proposal names the payee account by id (`party_bank_account_id`, never
     numbers); `propose` adds risk flags `bank_unverified`, `bank_recently_changed`,
     `bank_missing` (a supplier paid without naming one of its accounts) and `large_payment`; the
     `move_money` approval guard refuses approval while any of the first three holds.

Rejected: a new "manual" automation key to put every bank change in the Approvals queue — it would
change the approvals/autonomy CHECK constraints and the Automations screen; the verify endpoint is
the person-to-person control and the applier covers AI-proposed changes.
