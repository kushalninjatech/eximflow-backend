"""Built-in alert sources: one line per module; each registers itself on import."""

# --- #668 money and lc kinds
from app.services.alerts.sources import lc as _lc  # noqa: F401
from app.services.alerts.sources import lots, proceeds, registrations  # noqa: F401
from app.services.alerts.sources import money as _money  # noqa: F401


from app.services.alerts.sources import (  # noqa: F401
    lots,
    proceeds,
    registrations,
    # --- #669 sales and documents kinds
    sales_docs,
    # --- end #669
)
