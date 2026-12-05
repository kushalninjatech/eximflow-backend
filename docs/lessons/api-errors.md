# Lessons: API errors

- **Status before version**: refuse a closed/wrong-status record (409 with its code) *before* `ensure_version`; copy `outgoing_payment_service._locked`. Why: a repeated action with an old ETag must get the meaningful 409, not 412.
- **Validate inputs to the ticket's error codes in the service**; don't let a generic schema regex answer first. Why: clients branch on the named code.
- **Test stale-ETag (412), 404, validation and idempotent-replay paths.** Why: review bounces happy-path-only tests (TICKET_STANDARD §8).
- **Display strings go in `app/core/copy.py`; never "agent".** Why: hard rule 7 and one place for copy.
