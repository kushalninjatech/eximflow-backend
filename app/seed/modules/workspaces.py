"""The demo workspaces a seed module can target (the core seeders create them; #237)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.exceptions import ConfigError
from app.db.session import SessionMaker, system_session
from app.repositories.identity import TenantRepository
from app.seed.demo_data import DEMO_ORG, EU_ORG
from app.seed.modules.base import DemoWorkspace


@dataclass(frozen=True)
class WorkspaceSpec:
    """A demo workspace before its tenant id is known."""

    key: str
    org: str
    prefix: str
    country: str


DEMO_WORKSPACES: tuple[WorkspaceSpec, ...] = (
    WorkspaceSpec("meridian", DEMO_ORG, "demo_", "IN"),
    WorkspaceSpec("nordhafen", EU_ORG, "demo_eu_", "DE"),
    # --- #242 more workspaces
    WorkspaceSpec("harbourline", "org_demo_harbourline", "demo_hk_", "HK"),
    WorkspaceSpec("lakeshore", "org_demo_lakeshore", "demo_us_", "US"),
    WorkspaceSpec("gulfgate", "org_demo_gulfgate", "demo_ae_", "AE"),
    # --- end #242
)

__all__ = ["DEMO_WORKSPACES", "WorkspaceSpec", "resolve_workspaces", "tenant_id_for_org"]


async def tenant_id_for_org(sessions: SessionMaker, org: str) -> uuid.UUID:
    async with system_session(sessions) as s:
        tenant = await TenantRepository(s).get_by_external_org_id(org)
    if tenant is None:
        raise ConfigError(f"Demo workspace {org!r} does not exist; run the core demo seed first.")
    return tenant.id


async def resolve_workspaces(
    sessions: SessionMaker, specs: Sequence[WorkspaceSpec] = DEMO_WORKSPACES
) -> list[DemoWorkspace]:
    return [
        DemoWorkspace(s.key, s.org, s.prefix, s.country, await tenant_id_for_org(sessions, s.org))
        for s in specs
    ]
