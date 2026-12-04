# 0452 · System email through Resend; sign-in email stays with Clerk

- Status: accepted
- Date: 2026-12-05
- Amends: ADR 0076 (notifications and exports: the system mailer), 0069 (AWS cell deployment:
  SES was the planned mailer)

## Context

The system mailer port (`app/clients/mailer`) had only `fake` and `none`; the planned SES adapter
was never wired, so production could send no notification or support email. The owner set up
Resend on the verified `eximflow.online` domain with three mailboxes (`hello@`, `legal@`,
`kushal@`) and asked for system email from `notifications@` under a proper display name, and for
sign-in codes to come from `auth@`.

## Decision

1. **`MAILER_PROVIDER=resend`** (`app/clients/mailer/resend.py`) sends system email through
   Resend's REST API: one `POST /emails` per outbox item, with the outbox idempotency key as
   Resend's `Idempotency-Key`. Resend keeps a key for 24 hours; the outbox's 8 attempts with
   30 s doubling backoff (1 h cap) span about an hour, plus at most a quiet-hours deferral, so a
   retried item never sends twice. 409/429/5xx and network errors are retryable;
   400/401/403/404/422 are not. Production checks accept `none` or `resend`, and `resend` requires `RESEND_API_KEY`.
2. **One sender:** `MAILER_FROM_NAME <MAILER_FROM_ADDRESS>`, by default
   `EximFlow <notifications@eximflow.online>`, for member notifications, digests and support
   requests. `MAILER_REPLY_TO` (default `hello@eximflow.online`) is the default Reply-To; a support
   request replies to the requesting member's own address instead (`SystemEmail.reply_to`, taken
   from membership data, never from the request).
3. **Sign-in email is not ours.** Clerk keeps delivering its own verification codes, magic links,
   password resets and invitations; each template's From is set to `auth@eximflow.online` in the
   Clerk dashboard. We considered relaying them (Clerk `email.created` webhook with Clerk delivery
   off) and rejected it: the outbox is tenant-scoped (RLS) while sign-in happens before any
   workspace exists, and it would make signing in depend on our API and workers being up.

## Consequences

- SES (ADR 0069) is no longer the planned mailer; a cell may still add another adapter behind the
  same port.
- Resend is a paid service already chosen and set up by the owner; its domain and DNS records
  live in the owner's Resend and Cloudflare accounts.
- `SystemEmail` gains optional `body_html` and `reply_to`; existing producers are unchanged.
