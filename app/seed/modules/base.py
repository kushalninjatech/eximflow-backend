"""The seed-module contract (#237): independent, resumable demo data on top of the core workspaces.

A module seeds through the real API in-process (`ctx.api`), looks records up by natural keys before
creating them (so a half-finished run resumes), and returns how many records it created.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, ClassVar, Protocol

if TYPE_CHECKING:
    from app.seed.demo import DemoClient, DemoWorld
    from app.seed.modules.refs import WorkspaceRefs


@dataclass(frozen=True)
class DemoWorkspace:
    key: str  # "meridian" | "nordhafen" | later: "harbourline" | "lakeshore" | "gulfgate"
    org: str  # external org id, e.g. "org_demo_meridian"
    prefix: str  # auth subject prefix, e.g. "demo_" / "demo_eu_"
    country: str  # ISO2 home pack
    tenant_id: uuid.UUID


@dataclass
class SeedContext:
    world: DemoWorld
    ws: DemoWorkspace
    api: DemoClient  # owner by default; api.post(..., user="finance")
    now: datetime
    today: date
    rng: random.Random  # seeded per (module key, workspace key): deterministic
    refs: WorkspaceRefs  # lazily loaded through the API


class SeedModule(Protocol):
    key: ClassVar[str]  # unique, snake_case
    workspaces: ClassVar[tuple[str, ...]]  # which DemoWorkspace.key values it seeds

    async def run(self, ctx: SeedContext) -> int:
        """Seed the module's data; returns records created (0 when they all existed)."""
        ...


def marker_type(module_key: str) -> str:
    """The event type that records a module as seeded in a workspace."""
    return f"demo.seeded.{module_key}"
