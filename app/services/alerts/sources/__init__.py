"""Built-in alert sources: one line per module; each registers itself on import."""

# --- #668 money and lc kinds
from app.services.alerts.sources import lc as _lc  # noqa: F401
from app.services.alerts.sources import lots, proceeds, registrations  # noqa: F401
from app.services.alerts.sources import money as _money  # noqa: F401
