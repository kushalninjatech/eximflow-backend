"""Built-in alert sources: one line per module; each registers itself on import."""

from app.services.alerts.sources import lots, proceeds, registrations  # noqa: F401
