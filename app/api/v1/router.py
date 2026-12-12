"""Aggregates every v1 endpoint router by discovery (#799): this file names no feature module.

A module in `app/api/v1/endpoints/` or `app/api/webhooks/` is included when it defines a
module-level `router: APIRouter`, with `ROUTER_INCLUDE` as the `include_router` arguments (a dict,
or a list of dicts to include it more than once; default `{}`), at `ROUTER_ORDER` (default
`DEFAULT_ROUTER_ORDER`, after every module that existed at the split). A module's other routers are
listed in `EXTRA_ROUTERS` as `(order, router)` pairs. Routers are included sorted by
`(order, module name)`: FastAPI matches in that order, so `/x/special` needs a lower order than
`/x/{id}`.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable, Mapping
from types import ModuleType
from typing import Any

from fastapi import APIRouter

ROUTER_PACKAGES: tuple[str, ...] = ("app.api.v1.endpoints", "app.api.webhooks")
DEFAULT_ROUTER_ORDER = 10_000

type RouterEntry = tuple[int, str, APIRouter, Mapping[str, Any]]


def discovered_modules(packages: Iterable[str] = ROUTER_PACKAGES) -> list[ModuleType]:
    modules: list[ModuleType] = []
    for name in packages:
        package = importlib.import_module(name)
        for info in pkgutil.iter_modules(package.__path__):
            modules.append(importlib.import_module(f"{name}.{info.name}"))
    return modules


def router_entries(module: ModuleType) -> list[RouterEntry]:
    entries: list[RouterEntry] = []
    router = getattr(module, "router", None)
    if isinstance(router, APIRouter):
        order = int(getattr(module, "ROUTER_ORDER", DEFAULT_ROUTER_ORDER))
        include = getattr(module, "ROUTER_INCLUDE", {})
        for kwargs in include if isinstance(include, list) else [include]:
            entries.append((order, module.__name__, router, kwargs))
    for order, extra in getattr(module, "EXTRA_ROUTERS", ()):
        entries.append((int(order), module.__name__, extra, {}))
    return entries


def build_api_router(packages: Iterable[str] = ROUTER_PACKAGES) -> APIRouter:
    entries = [e for module in discovered_modules(packages) for e in router_entries(module)]
    # Stable sort: a module's routers with the same order keep the order they are listed in.
    entries.sort(key=lambda e: (e[0], e[1]))
    api_router = APIRouter()
    for _, _, router, kwargs in entries:
        api_router.include_router(router, **kwargs)
    return api_router


api_router = build_api_router()
