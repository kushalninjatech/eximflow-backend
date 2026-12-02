# 0115 · Tally bridge identity: per-workspace bridge keys

- Status: accepted
- Date: 2026-12-02
- Implements: BUILD_PROMPT §12 ("per-tenant API keys for the Tally bridge (scoped, rotatable)"),
  §13 (Tally); API_PLAN §14 TLY-01 rows
- Builds on: ADR 0009 §6 and 0035 §4 (tenant lookups through SECURITY DEFINER functions), 0066
  (rate limits, log redaction)

## Context

Tally Prime runs on the customer's Windows PC and is not on the internet; a small program there
(the bridge, ADR 0118) polls our API. It has no person signed in, so it can't use a Clerk token,
and a long-lived credential sitting on an office PC must be narrow, replaceable and revocable.

## Decision

1. **Key format** `eftb_<key_id>.<secret>`: `key_id` 16 base32 characters (80 random bits,
   public: lists, audit, logs), `secret` 43 base64url characters (256 random bits). The prefix
   lets secret scanners (gitleaks) recognise a leaked key. Shown once (create, rotate); the
   database keeps `sha256(token)` (`tally_bridge_keys.secret_hash`), compared with
   `hmac.compare_digest`. A slow password hash adds nothing for 256 random bits.
2. **Finding the workspace.** A bridge request names no workspace. `tenant_for_tally_bridge_key
   (text)`, a SECURITY DEFINER function owned by `eximflow_scheduler`, returns the tenant id of an
   active key that is not past its overlap, nothing else. The key row is then read and its hash
   checked inside that workspace's own RLS transaction. `key_id` is unique across workspaces.
3. **Scope.** Bridge routes (`/bridge/tally/register`, `/jobs`, `/jobs/{id}/result`) accept only a
   bridge key (their own OpenAPI security scheme, `TallyBridgeKey`); user routes accept only user
   tokens. The request runs as `actor_type=system` in the key's workspace; the key can lease and
   report that workspace's Tally work and nothing else (tested: a key from workspace A never
   leases, reports or reads B's items).
4. **Rotation with overlap.** `POST /integrations/tally/bridge-keys/{id}/rotate {overlap_hours
   0-168, default 24}` returns a new key and sets the old key's `expires_at` (never later than it
   already had), so the bridge can be switched over between polls. `…/revoke` stops a key at
   once. States shown: active, expiring, expired, revoked.
5. **Last seen.** `last_used_at` / `last_used_ip` on the key (written at most once a minute per
   key and address), `last_seen_at` on the registered machine (`tally_bridges`); the status
   shows online/offline (`TALLY_OFFLINE_AFTER_S`, default 5 minutes).
6. **Limits and audit.** Refused keys count towards the per-IP sign-in failure limit (ADR 0066);
   accepted keys are limited per key (`TALLY_BRIDGE_REQUESTS_PER_MINUTE`, default 120, fail
   open). Key management is owners and admins (`integrations:manage`) and is rate limited as a
   sensitive action. Create, rotate, revoke and a machine's (re)registration are audited with the
   key's hint, never the secret. Log redaction already scrubs bearer tokens.

## Consequences

- A stolen key reaches one workspace's Tally queue: it can read the vouchers waiting to be posted
  and report fake outcomes. Revoking it (one click) stops it; the bridge machine and IP are on
  the status screen.
- Workspace data exports include the key hashes (useless without the secrets).
