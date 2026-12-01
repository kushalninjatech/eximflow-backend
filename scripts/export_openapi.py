"""Write the OpenAPI document client repos generate their types from (ADR 0001).

uv run python scripts/export_openapi.py openapi.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.main import create_app


def main(out: str = "openapi.json") -> None:
    spec = create_app().openapi()
    Path(out).write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:2])
