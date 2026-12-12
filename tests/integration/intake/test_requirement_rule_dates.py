"""Requirement analysis reads the rules in force on the buyer's delivery window (#732)."""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.db.session import tenant_session
from app.models.orders import Requirement
from app.repositories.identity import TenantRepository
from app.repositories.intake import CatalogueItem
from app.services.requirement_analysis_service import Normalised
from tests.integration.conftest import Workspace
from tests.integration.intake.support import ctx_of, make_env

FOOD = CatalogueItem(
    id=uuid.uuid4(),
    sku="FOOD-732",
    name="Cumin seeds (synthetic)",
    hs_code=None,
    unit="KGM",
    category="food",
    description=None,
    default_packing=None,
    origin_country="IN",
    attributes={"flags": ["food", "not-a-flag", 7]},
    version=1,
)


@pytest.mark.parametrize(
    ("delivery_from", "earliest", "expected", "other"),
    [
        (date(2026, 5, 15), None, "Decree 248", "Decree 280"),
        (date(2026, 7, 1), date(2026, 5, 15), "Decree 280", "Decree 248"),
        (None, date(2026, 5, 15), "Decree 248", "Decree 280"),
    ],
)
async def test_ac4_requirement_analysis_uses_the_requested_window(
    ws: Workspace, delivery_from: date | None, earliest: date | None, expected: str, other: str
) -> None:
    env = await make_env(ws)
    ctx = ctx_of(ws)
    req = Requirement(
        trade_direction="export", destination_country="CN", delivery_from=delivery_from
    )
    async with tenant_session(ctx, ws.sessions) as s:
        tenant = await TenantRepository(s).get(ctx.tenant_id)
        docs, _ = await env.analyser()._documents(
            ctx, s, req, Normalised(earliest=earliest), [FOOD], tenant
        )
    [gacc] = [d for d in docs if d.code == "REG_GACC_FOOD"]
    assert gacc.reasons
    assert all(expected in r for r in gacc.reasons)
    assert not any(other in r for r in gacc.reasons)
