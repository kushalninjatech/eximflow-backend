"""The app's OpenAPI document, built once per test process.

Building it walks ~650 paths and takes 2-12 s; the tests that read it used to build it again on
a fresh app every time (#719). Routes don't depend on dependency overrides or on per-test
settings, so one build serves them all. Every call returns its own copy, so a test can't change
what the next one reads.
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any


@cache
def _document() -> str:
    from app.main import create_app

    return json.dumps(create_app().openapi())


def openapi_spec() -> dict[str, Any]:
    spec: dict[str, Any] = json.loads(_document())
    return spec
