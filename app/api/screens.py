"""`x-screens`: which screens of the product use an operation (ADR 0081).

The ids are the Screens column of `docs/product/API_PLAN.md` (e.g. `SHP-03`, `PTY-03b`), so the
frontend can find the endpoints behind a screen and `scripts/api_coverage.py` can check the plan
against the code. Used in endpoint decorators:

    @router.get("/shipments", openapi_extra=screens("SHP-01", "SHP-02"))
"""

from __future__ import annotations

import re
from typing import Any

SCREEN_ID = re.compile(r"^[A-Z]{1,4}-\d{2}[a-z]?$")
EXTENSION = "x-screens"


def screens(*ids: str) -> dict[str, Any]:
    """`openapi_extra` for an endpoint: its screen ids, de-duplicated and sorted."""
    bad = [i for i in ids if not SCREEN_ID.match(i)]
    if bad or not ids:
        raise ValueError(f"screen ids must look like SHP-03 or PTY-03b: {bad or 'none given'}")
    return {EXTENSION: sorted(set(ids))}
