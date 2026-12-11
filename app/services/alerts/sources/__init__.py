"""Built-in alert sources: one line per module; each registers itself on import."""

# Kinds: lots, proceeds, registrations (#651); lc, money (#668); sales_docs (#669).
from app.services.alerts.sources import lc as _lc  # noqa: F401
from app.services.alerts.sources import (  # noqa: F401
    lots,
    proceeds,
    registrations,
    sales_docs,
)
from app.services.alerts.sources import money as _money  # noqa: F401

# --- #661 money at risk: incentives not claimed, scrips expiring
from app.services.alerts.sources import money_at_risk as _money_at_risk  # noqa: F401

# --- #885 caution alert: unrealised proceeds near the regulator's limit
from app.services.alerts.sources import proceeds_caution as _proceeds_caution  # noqa: F401

# --- end #885
