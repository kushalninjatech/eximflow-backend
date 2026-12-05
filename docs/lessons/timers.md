# Lessons: timers and registries

- **New timer kinds get a `TIMER_KIND_LABELS` entry.** Why: dead letters otherwise show raw kind ids (#236).
- **Every registry you extend (timer kinds, permissions, event types, subject kinds, notification kinds) has an inventory test listing them exactly: find it (`grep -rn "<existing kind>" tests`) and update/run it.** Why: these tests fail on dev after merge if skipped (e.g. `test_default_registry_handles_cutoff_reminders`).
- **Register handlers in `timer_handlers.py` (one marked block at the end); handlers are idempotent.** Why: the dispatcher only claims registered kinds and may redeliver.
- **Test timers through `TimerDispatchService.fire_due`, and idempotency by redelivery.** Why: calling the handler directly never tests the dispatch wiring.
