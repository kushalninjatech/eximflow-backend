"""Runs the registered seed modules after the core demo seeders (#237)."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.exceptions import ConfigError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.seed.modules.base import DemoWorkspace, SeedContext, SeedModule, marker_type
from app.seed.modules.refs import WorkspaceRefs

if TYPE_CHECKING:
    from app.seed.demo import DemoWorld

log = get_logger("seed.modules")

SKIPPED = -1


class UnknownModuleError(ValueError):
    def __init__(self, unknown: Sequence[str], known: Sequence[str]) -> None:
        self.unknown = list(unknown)
        self.known = list(known)
        super().__init__(
            f"unknown seed module {', '.join(repr(k) for k in self.unknown)}; "
            f"known: {', '.join(self.known)}"
        )


class MarkerStore(Protocol):
    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool: ...

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None: ...


class EventMarkers:
    """`demo.seeded.<module key>` events in the workspace, like the core seeders' `demo.seeded`."""

    def __init__(self, world: DemoWorld) -> None:
        self._world = world

    @staticmethod
    def _ctx(ws: DemoWorkspace) -> TenantContext:
        return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)

    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool:
        async with tenant_session(self._ctx(ws), self._world.sessions) as s:
            return await EventRepository(s).exists_of_type(marker_type(module_key))

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None:
        ctx = self._ctx(ws)
        async with tenant_session(ctx, self._world.sessions) as s:
            await EventRepository(s).append(
                ctx,
                type=marker_type(module_key),
                subject_type="tenant",
                subject_id=ws.tenant_id,
                payload={"created": created},
            )


def known_keys(modules: Sequence[type[SeedModule]] | None = None) -> list[str]:
    if modules is None:
        from app.seed.modules import MODULES

        modules = MODULES
    return [m.key for m in modules]


def check_only(only: set[str] | None, modules: Sequence[type[SeedModule]] | None = None) -> None:
    """Raise `UnknownModuleError` when `only` names a module that is not registered."""
    known = known_keys(modules)
    unknown = sorted(only - set(known)) if only else []
    if unknown:
        raise UnknownModuleError(unknown, known)


def module_rng(module_key: str, workspace_key: str) -> random.Random:
    # Synthetic data, not security; a string seed is stable across processes.
    return random.Random(f"{module_key}/{workspace_key}")  # noqa: S311


async def run_modules(
    world: DemoWorld,
    workspaces: Sequence[DemoWorkspace],
    *,
    only: set[str] | None = None,
    now: datetime | None = None,
    modules: Sequence[type[SeedModule]] | None = None,
    markers: MarkerStore | None = None,
) -> dict[str, dict[str, int]]:
    """Run each registered module (in registry order) in the workspaces it declares.

    Returns module key -> workspace key -> records created, or `-1` when the module was already
    seeded there. A module that raises leaves no marker, so the next run resumes it."""
    if not get_settings().allows_fakes:
        raise ConfigError("The demo seed runs only in development or test (APP_ENV).")
    if modules is None:
        from app.seed.modules import MODULES

        modules = MODULES
    check_only(only, modules)
    store = markers or EventMarkers(world)
    stamp = (now or clock.now()).replace(microsecond=0)
    report: dict[str, dict[str, int]] = {}
    for module_cls in modules:
        if only is not None and module_cls.key not in only:
            continue
        for ws in workspaces:
            if ws.key not in module_cls.workspaces:
                continue
            if await store.is_seeded(ws, module_cls.key):
                report.setdefault(module_cls.key, {})[ws.key] = SKIPPED
                log.info("seed_module_skipped", module=module_cls.key, workspace=ws.key)
                continue
            api = world.client(ws.org, ws.prefix)
            try:
                ctx = SeedContext(
                    world=world,
                    ws=ws,
                    api=api,
                    now=stamp,
                    today=stamp.date(),
                    rng=module_rng(module_cls.key, ws.key),
                    refs=WorkspaceRefs(api),
                )
                created = await module_cls().run(ctx)
            finally:
                await api.http.aclose()
            await store.mark(ws, module_cls.key, created)
            report.setdefault(module_cls.key, {})[ws.key] = created
            log.info("seed_module_done", module=module_cls.key, workspace=ws.key, created=created)
    return report
