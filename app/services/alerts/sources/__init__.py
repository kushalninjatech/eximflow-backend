"""Built-in alert sources: one line per module; each registers itself on import."""

# Kinds: lots, proceeds, registrations (#651); lc, money (#668); sales_docs (#669).
from app.services.alerts.sources import lc as _lc  # noqa: F401
from app.services.alerts.sources import (  # noqa: F401
    lots,
    proceeds,
    registrations,
    sales_docs,
)


# --- #668 money and lc kinds
from app.services.alerts.sources import lc as _lc  # noqa: F401
from app.services.alerts.sources import lots, proceeds, registrations  # noqa: F401
from app.services.alerts.sources import money as _money  # noqa: F401
