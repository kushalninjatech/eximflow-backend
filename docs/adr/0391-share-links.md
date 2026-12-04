# 0391 · Share links: read-only, expiring links for people outside the workspace

- Status: accepted
- Date: 2026-12-04
- Extends: ADR 0146 (API keys: token design), 0145 (field hiding), 0130 (legal entities), 0096
  (a person's own action as its approval), 0009 §6 (SECURITY DEFINER tenant lookups)
- Screens: SHP-21 (share dialog), `/share-links` list · Build Map: BM-167 · Ticket: #214

## Context

Exporters forward PDFs by email to a CHA, a forwarder or a buyer who has no account. A share link
replaces that: a read-only, expiring link to a shipment, or to a chosen set of its documents, that
the person copies and sends themselves. This ADR covers the workspace side and the token store;
the public page the link opens is #222, and full portals are P2.

## Decision

1. **Token.** The API-key design (ADR 0146) with the prefix `shl_`: `shl_<key_id>.<secret>`,
   `key_id` 16 lowercase base32 characters (80 bits, public), `secret` 43 base64url characters
   (256 bits). Only `sha256(token)` is stored, with the `key_id` (unique across workspaces) and
   `token_hint`, the token's last four characters (232 bits of the secret stay unknown). The token
   and its URL `{WEB_APP_URL}/s/{token}` are returned once, on create. Logs carry the link id and
   the hint only; audit and events never carry the token or its hash. Matching is constant-time
   (`hmac.compare_digest`). A slow password hash buys nothing against 256 random bits.
2. **What is shared.** A whole shipment (`subject_type: shipment`, `document_ids` empty: the public
   page shows its final documents at view time) or a document set (`document_set`: at least one
   document, every one a live document of that shipment; 422 `document_set_empty` /
   `documents_not_on_shipment`, the latter listing the offending ids). A whole-shipment link that
   names documents is refused (422 `document_ids_not_allowed`) rather than silently ignored.
   Archived or cancelled shipments can't get new links (409 `shipment_not_shareable` with the
   state); existing links are not touched by a later cancel (revoke them by hand). Every read joins
   the shipment, so a member limited to some legal entities sees and revokes only the links of
   shipments they can see.
3. **Expiry and revocation.** Expiry is required, in the future and at most 90 days ahead (422
   `expiry_out_of_range`). Revocation is immediate and permanent; revoking again answers 204 and
   writes nothing (no second audit row). Status is derived, never stored: `revoked` if
   `revoked_at`; else `pending_approval` if not `approved`; else `expired` once `expires_at` has
   passed; else `active`. The list filters on the same rule in SQL.
4. **Commercial values and downloads.** A member who can't see costs on documents
   (`field_visible(policy, cost, document)`: finance, trade writers, and no custom rule hiding
   them) can't share commercial values (403 `share_commercial_not_allowed`). Plain links (final
   documents, no commercial values, no downloads) need no approval.

   **The approval rule (option C).** The ticket asked for commercial values or downloads requested
   by a member without `approvals:decide` to be proposed through `ApprovalService.propose` and held
   at `pending_approval` until approved. `propose` takes a `ProposalCreate` whose `automation` is an
   `AutomationKey`; a person's own request is recorded as automation `manual` (ADR 0096), which
   `ProposalCreate` can't carry, and the orchestrator ruled that the approval service's internals
   are not changed for this ticket. So, per the orchestrator's fallback, such a request is refused:
   403 `share_link_needs_approver` (ask a colleague who approves, or turn the options off). No
   approval, action type or applier is added. Every built-in role that has `trade:write` also has
   `approvals:decide`, so the refusal reaches only custom roles. The `approved` and `approval_id`
   columns exist so that a later approval path (a `share_externally` internal action proposed as
   `manual`, applied by an applier that activates or revokes the link) can hold links at
   `pending_approval` without a migration.
5. **Lookup in any state.** `tenant_for_share_link(p_key_id text) RETURNS uuid` is a SECURITY
   DEFINER function owned by the scheduler role (it bypasses RLS), with `search_path = public,
   pg_temp`, EXECUTE for the app role only and nothing for PUBLIC: exactly `tenant_for_api_key`
   (migration 0075). It returns the owning tenant of the key id whatever the link's state, and NULL
   only for an unknown key id. #222 opens the tenant's transaction, compares the token's hash and
   only then looks at the state, so someone without the secret learns nothing beyond "a link with
   this public id exists", and the real recipient can be told "expired" or "revoked".
6. **No login for the recipient.** The recipient is an outside person with no account; the secret
   in the link is the credential, bounded by expiry, revocation and read-only scope. Accounts for
   outside parties are portals (P2).
7. **Idempotency.** Create takes `Idempotency-Key`. The token can't be shown again (only its hash
   is kept, and the idempotency store keeps only the link's id), so a retry with the same key
   creates nothing and answers 409 `share_token_shown_once` with `share_link_id`: revoke that link
   and create a new one.
8. **Audit and events.** `share_link.created` and `share_link.revoked` (subject `share_link`), with
   the shipment id, recipient name and token hint. `view_count` and `last_viewed_at` are written by
   #222; this ticket creates the columns.

## Consequences

- The frontend's `ShareLinkStatus` gains `pending_approval` (never returned until an approval path
  exists) and must handle 403 `share_link_needs_approver` in the dialog.
- `WEB_APP_URL` must be set per cell; it defaults to `http://localhost:3000`.
- Moving to the approval path later is additive: an action type, its CHECK value, an applier, and
  a `ProposalCreate` that can carry `manual`.
