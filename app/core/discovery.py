"""Import every module of a package (#799): feature modules need no line in a shared file."""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable
from types import ModuleType


def import_submodules(package: str, path: Iterable[str]) -> list[ModuleType]:
    """Every module under `path` (a package's `__path__`), imported in name order; modules already
    imported are returned as they are."""
    return [
        importlib.import_module(info.name)
        for info in sorted(pkgutil.walk_packages(list(path), f"{package}."), key=lambda i: i.name)
    ]
