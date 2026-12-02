"""Write the public API's OpenAPI document (ADR 0146): only the operations flagged `x-public`
and the schemas they use. Customers' integrations generate their clients from it.

uv run python scripts/export_public_openapi.py openapi.public.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.core.public_api import public_spec
from app.main import create_app


def main(out: str = "openapi.public.json") -> None:
    spec = public_spec(create_app().openapi())
    Path(out).write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:2])
