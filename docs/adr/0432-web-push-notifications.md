# 0432 · Web push notifications

- Status: accepted
- Date: 2026-12-06
- Extends: ADR 0076 (notifications and exports), ADR 0027 (outbox), ADR 0067 (field encryption), ADR 0004 (clients behind interfaces)
- Ticket: #98 (epic E12)

## Context

Members who install the web app (or allow notifications in the browser) should get a push for
the notifications they choose even with the app closed. The frontend already registers a service
worker and calls `POST`/`DELETE /me/push-subscriptions`.

## Decision

1. **Standard Web Push**: VAPID (RFC 8292) and `aes128gcm` payload encryption (RFC 8291) over
   RFC 8030. Library `pywebpush==2.5.0` (PyPI, released 2026-08-29; pulls `py-vapid`, `http-ece`,
   `aiohttp`; requires Python 3.10+). It is the only new runtime dependency. `pywebpush.webpush` is
   synchronous (`requests`), so `PyWebPushClient` runs it in `asyncio.to_thread`; the library's own
   `webpush_async` is not used. The library ships no type information (mypy override).
2. **Port and adapters** (`app/clients/push/`): `WebPushClient.send(target, message, ttl_s)`;
   `PyWebPushClient` (real), `FakeWebPushClient` (tests), `build_push_client` (None without keys).
3. **Settings**: `WEB_PUSH_VAPID_PUBLIC_KEY`, `WEB_PUSH_VAPID_PRIVATE_KEY` (secret),
   `WEB_PUSH_SUBJECT` (`mailto:`), `WEB_PUSH_TIMEOUT_S`. All three keys present = on; otherwise the
   channel is off: `GET /me/push-config` answers `enabled: false, public_key: null` and nothing is
   enqueued. No error.
4. **Table `push_subscriptions`** (tenant-owned, forced RLS): `endpoint` unique per workspace,
   `p256dh` and `auth` encrypted at rest with the field-encryption helper, `user_agent`,
   `last_success_at`, `failure_count`, `disabled_at`. A subscription is a device registration, not a
   business record: `DELETE` turns it off (`disabled_at`), it is not removed, and registering the
   same endpoint again turns it back on with the same id.
5. **Channel and defaults**: `NotificationChannel.PUSH`. Preferences per kind gain `push` (default
   on for `approval_waiting`, `cutoff_near`, `payment_overdue`, `mention`; off for the rest), read
   and written beside `in_app` and `email`; a kind a member never set keeps its default.
6. **Delivery only through the outbox** (hard rule 4): for each new notification of a push-enabled
   kind, `notification_rules.produce` enqueues one `notification.push` item per active subscription
   of the recipient (idempotency key `notification-push:<notification>:<subscription>`).
   `PushDeliverySender` is registered like `notification.email`'s sender (`build_action_senders`);
   the dispatcher is unchanged. Before sending it re-checks, inside the tenant's transaction, that
   the subscription is on, still belongs to the notification's recipient, and the recipient is an
   active member who may read the record (`notification_delivery.push_recipient_problem`).
7. **Minimal payload**: `{title, body, url}` only. The text is one fixed line per notification kind
   (`copy.NOTIFICATION_PUSH_TEXT`, "An approval is waiting"), never taken from the notification, so
   no amount, party or document number reaches a lock screen. `url` is an in-app path
   (`/notifications`); the app shows the details after unlock.
8. **Failure handling**: 404/410 from the push service turns the subscription off at once; any
   other failure adds one to `failure_count`, the fifth in a row turns it off (audit and event
   `push_subscription.disabled`); a success resets the count. 429, 5xx and network errors are retried
   by the outbox; other 4xx are not.
9. **Same endpoint, another member**: a browser another member of the workspace signs in on is
   theirs now; registering its endpoint moves the subscription to the caller (audit
   `taken_over`, with the previous user id in `changes`), but only when the keys sent match the
   stored ones or the old registration is already off; a live device of another member with
   different keys is refused (409 `push_device_in_use`), so knowing an endpoint cannot break
   someone's push so earlier pushes never reach the new person's lock screen (the sender also refuses
   items whose notification is not the device owner's).

## Consequences

- Disabled subscriptions (endpoint and encrypted keys) are kept: they are tiny, the encrypted
  keys are useless without the endpoint's push service, and re-registering reuses the same id.
  A purge of rows disabled for a long time is a follow-up job (not in this ticket's Owns).
- If the VAPID keys are removed while `notification.push` items are pending, no sender is
  registered for that kind; the dispatcher fails each item cleanly (`no_handler`) instead of
  retrying forever.

- Only notifications produced by `notification_rules` push today. Notifications written by the
  timer-driven services (scrip, guarantee, facility, case, job-work) keep in-app and email; they can
  call `enqueue_pushes` the same way (follow-up).
- TODO(verify): behaviour against a real push service (FCM, Mozilla autopush, Apple) and the
  production VAPID keys; the unit tests exercise the library's real encryption against a local key
  pair and a stubbed HTTP call.
