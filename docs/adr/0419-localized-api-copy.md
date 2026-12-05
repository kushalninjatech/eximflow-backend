# 0419 · API copy in the person's language: lazy copy groups over per-language YAML catalogs

- Status: accepted
- Date: 2026-12-06
- Extends: ADR 0124 (document label catalogs), ADR 0076 (notifications)
- Screens: every screen that shows an API error, notification or system email; SH-07 (profile
  language) · Ticket: #338 (epic E11, Build Map BM-24 backend side; the UI catalogs are E14 #15)

## Context

The web app speaks Arabic, Spanish and French, but every error detail, validation message and
notification the backend writes came from `app/core/copy.py` in English. Rewriting thousands of
call sites (`copy.ORDERS["requirement_not_found"]`) to pass a language was not an option.

## Decision

1. **English stays the source** in `app/core/copy.py`. Each top-level group may have a catalog
   per language at `app/core/copy_catalogs/<lang>/<GROUP>.yaml` holding any subset of its keys;
   nested groups (`NOTIFICATION_TEXT`) translate sub-key by sub-key. A missing key is English.
2. **Lazy groups.** `app.core.localization.LocalizedGroup` is a `dict` subclass: it *stores* the
   English text and *reads* (`[]`, `get`, `items`, `values`, `dict(x)`, `{**x}`, `copy`, `|`,
   `format_map`, `json.dumps`) in the current language. A dict subclass rather than a bare
   `Mapping`, so every existing use (dict methods, writes, `MappingProxyType`, pydantic, mypy's
   `dict[...]` annotations) keeps working without touching call sites. A block at the end of
   `copy.py` wraps every top-level dict; `localization.install()` at start-up wraps any group
   appended after that block. `group.english(key)` reads English whatever the language.
3. **The current language** is a ContextVar (safe across threads and tasks):
   `LanguageMiddleware` (pure ASGI, `app/api/middleware/language.py`) opens a scope per request
   from the best `Accept-Language` match among the API languages (RFC 9110 q-weights; `fr-CA` →
   `fr`), else `en`; authentication (`AuthService.resolve`) then calls
   `use_member_language(user.locale)`, which wins when the API speaks it (a profile language
   without a catalog falls back to the header). `copy_language(lang)` fixes the language for a
   block (workers, and text written for someone else); outside every scope copy is English.
4. **Responses.** Every response carries `Content-Language` (unless the route set one). A
   problem+json answered in another language than English gets the translated `title` (the
   `PROBLEM_TITLES` group, keyed by the `type` slug) and `"lang": "<code>"`; `type`, `status` and
   every `code` never change (clients key on codes). An English problem is byte-identical to
   before: no `lang` member, so a missing `lang` means English (a deliberate deviation from the
   ticket's contract, for AC6). `lang` names the response's language (as `Content-Language`
   does): the title is always translated, but a `detail` from a group without a catalog yet is
   still English. Every response also carries `Vary: Accept-Language`; a 500 built by
   Starlette's outermost error middleware is outside the language scope (English, no headers).
5. **Notifications** are rendered per recipient inside `copy_language(member.language)` (title,
   body, email footer), so a member reads their own language and never the actor's; the daily
   digest email (subject, intro, footer) likewise. `Member` carries the profile language.
6. **Catalogs are read once and frozen** (`install()` from `create_app`/the middleware); no file
   is read per request. Validation (start-up and `tests/core/test_copy_catalogs.py`): every key
   exists in English with the same shape and the same `{placeholders}`; values are non-empty
   strings; never the word "agent" in any language (`agent*`, `وكيل`, `وكلاء`); a header comment
   states the review state (`# review: pending-native-speaker` until a native speaker reviews).
7. `GET /api/v1/reference/languages` (`list_supported_languages`) lists the languages with
   `api` (has API catalogs) and `documents` (has a compose catalog, ADR 0124); names come from the
   `LANGUAGE_NAMES` group, so they are themselves localized (`Vary: Accept-Language`).
8. First catalogs (ar, es, fr): `ORDERS`, `SHIPMENT`, `PAYMENTS`, `VALIDATION_MESSAGES`,
   `RECORDS`, `ARCHIVE`, `NOTIFICATIONS`, `NOTIFICATION_TEXT`, `PROBLEM_TITLES`,
   `LANGUAGE_NAMES`. Document wording (PDFs) stays in compose (ADR 0124, E06 #142).

## Consequences

- New copy groups need nothing: they are wrapped automatically. Reviewers check that a group added
  after the #338 block still ends up wrapped (it does at start-up) and that new catalog keys pass
  `test_copy_catalogs.py`.
- Strings captured at import time (module-level constants built from copy, such as the report
  option maps in `app/core/reports.py`) stay English. They are not in the first catalogs.
- Text a request *stores* (activity lines, validation results kept on a record) is written in the
  request's language once that group has a catalog. The first catalogs are error and notification
  groups; a group whose text is stored for others should store codes, or use
  `localization.english(group, key)` (the notification-preferences audit summary does).
- Timer handlers that render one notification text for many recipients (`scrip_timers`,
  `guarantee_timers`, `facility_timers`, `case_timers`, `job_work_service`) run outside requests
  and stay English until they render per recipient like `notification_rules.produce` (follow-up
  #571).
