# 0026 · Approvals, autonomy policies and outbound safety

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §10, §12 (outbound scanner), CLAUDE.md rules 2 and 3; builds on ADR 0002

## Decision

1. **One entry point.** Every automation proposes through `ApprovalService.propose(ProposalCreate)`. The
   proposal carries recipients as a party id + contact ids only; a payload containing address-like keys
   (`to`, `email`, `phone`, `iban`...) is rejected by the schema. Addresses are resolved from `contacts`
   (email / WhatsApp number) inside the service, again at approval time, and again by the dispatcher,
   which refuses to send if they changed after approval.
2. **Routing is pure and fails closed** (`app/core/autonomy.decide_route`). Automatic only when: the
   action is not NEVER_AUTOMATIC; the recipient is not new (no sent message to every contact), not a
   government system; no risk flags (caller's or scanner's); an autonomy policy exists for the *exact*
   automation × action type × recipient class (no wildcards, per rule 2); level is not `always_ask`;
   every condition (`channels`, `party_ids`, `max_amount`+`currency`) is understood and met; and for
   `ask_if_unsure` the calibrated confidence ≥ threshold (default 0.90). Unknown condition keys block.
3. **NEVER_AUTOMATIC** = move money, change bank details, government filing, accept LC amendment,
   change buyer commitments (price/quantity/dates), delete data. Enforced three times: in `decide_route`,
   in `policy_violation` (policies can't be stored above `always_ask` for these or for
   `government`/`new_recipient` classes), and by CHECK constraints on `autonomy_policies` and
   `approvals` (a policy-decided approval can't be one of these, a sensitive class or a first contact).
4. **"Done for you" is an approval decided by a policy**: status `approved`, `decided_by` NULL,
   `autonomy_policy_id` set, outbox item held 30 s (`not_before`) for undo. So every outbox item traces
   to a person's decision or to the exact policy that allowed it (property-tested).
5. **Recipient classes** come from party roles (most sensitive wins: bank > customer > supplier >
   forwarder/broker/line/trucker > other); `government` for filings; first contact is a flag shown as the
   `new_recipient` class. Policies key on the role class, so "allow similar" works after a first message.
6. **"Allow similar"** (owner/admin only, never for never-automatic or sensitive classes) raises the exact
   policy to at least `ask_if_unsure` — the safer of the two automatic levels — and, if it wasn't
   automatic before, scopes it to the approval's party (`party_ids` condition, extended on later
   "allow similar" for other parties). It never lowers a level.
7. **Approval limits.** Only actions whose spec `affects_money` are checked. A member's limit
   (`memberships.approval_limit_*`) must be in the same currency (no FX guesses) and ≥ the amount;
   without a limit only the owner may approve money actions. Refusal is 403 and changes nothing.
8. **Edits** are limited to message `subject`/`body`/`attachments`, stored as a structured word-level
   diff (`approvals.edit_diff`, `feedback.diff`), and the final text is re-scanned; recipients are never
   editable in an approval (reject and re-draft instead).
9. **Outbound scanner** (`app/core/outbound_scanner.py`, pure): other parties' prices (price facts are
   supplied by a `PriceFactsSource`; empty until Orders/quotations exist), bank details (IBAN mod-97,
   account/SWIFT/routing codes with keywords) to non-banks, links outside our domains and the recipient
   party's email domains/website, prompt-injection phrases, and ≥8-word runs copied from the untrusted
   inbound message that contain instruction cues. Every finding blocks: the approval is flagged and
   can't be approved until edited clean. Only messages are scanned (internal decisions like a bank
   detail change legitimately carry such data and are never automatic anyway).
10. **Earned autonomy** stats live on the exact policy row (created at `always_ask` on first decision).
    Suggest raising one step after N (default 20) consecutive approvals without edits, lowering one step
    after a rejection or an undo; suggestions are shown, never applied.
11. **Expiry** is timer-driven (`approval.expire`, deduped per approval); an approval past `expires_at`
    is refused (409) even before the timer fires.

## Consequences

- Non-message approvals (finalize document, choose freight quote...) write `approval.<action_type>`
  outbox items; until their modules register handlers, the dispatcher fails them visibly (`no_handler`).
- Policies are per exact key, so the Automations screen shows a list of policies per automation; the
  automation's level is the most permissive among them.
