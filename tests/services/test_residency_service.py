"""Residency notes (#74): the service maps a pack's residency facts per country and per entity,
without a database. Tests assert the facts they rely on are present, never a pack's exact set."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.constants import ActorType
from app.core.exceptions import NotFoundError
from app.core.tenancy import TenantContext
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.services.residency_service import ResidencyService


def _service(
    home_cell: str,
    countries: list[str],
    scope: frozenset[uuid.UUID] | None = None,
    ids: list[uuid.UUID] | None = None,
) -> tuple[ResidencyService, list[uuid.UUID]]:
    tenant = SimpleNamespace(home_cell=home_cell, timezone="UTC", country="IN")
    ids = ids or [uuid.uuid4() for _ in countries]
    rows = [SimpleNamespace(id=i, country=c) for i, c in zip(ids, countries, strict=True)]

    class Tenants:
        async def get(self, _id: uuid.UUID) -> Any:
            return tenant

    class Entities:
        async def all_live(self) -> list[Any]:
            return rows

    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM, entity_scope=scope)
    service = ResidencyService(
        ctx, cast(TenantRepository, Tenants()), cast(LegalEntityRepository, Entities())
    )
    return service, ids


async def test_country_lists_cells_and_rules_with_provenance() -> None:
    service, _ = _service("in-1", [])
    ca = await service.for_country("ca")
    assert ca.country == "CA"
    assert {"ca-1", "us-1"} <= set(ca.suggested_cells)
    assert {"CBSA_RECORDS_IN_CANADA", "CRA_RECORDS_IN_CANADA"} <= {r.code for r in ca.rules}
    cbsa = next(r for r in ca.rules if r.code == "CBSA_RECORDS_IN_CANADA")
    assert cbsa.records_in_country is True
    assert "D17-1-21" in cbsa.legal_basis
    assert cbsa.summary
    assert cbsa.authorisation
    for rule in ca.rules:  # AC4
        assert rule.status == "verified"
        assert rule.sources
        assert all(src.startswith("https://") for src in rule.sources)
        assert rule.verify is None


async def test_pack_without_residency_facts_is_empty_not_invented() -> None:
    service, _ = _service("in-1", [])
    read = await service.for_country("_global")
    assert (read.suggested_cells, read.rules) == ([], [])


async def test_unknown_country_is_not_found() -> None:
    service, _ = _service("in-1", [])
    with pytest.raises(NotFoundError):
        await service.for_country("ZZ")


async def test_workspace_matches_suggestion_per_entity() -> None:
    service, (in_id, ca_id) = _service("in-1", ["IN", "CA"])
    read = await service.for_workspace()
    assert read.home_cell == "in-1"
    by_id = {e.entity_id: e for e in read.entities}
    assert "in-1" in by_id[in_id].suggested_cells
    assert by_id[in_id].matches_suggestion
    assert {"ca-1", "us-1"} <= set(by_id[ca_id].suggested_cells)
    assert not by_id[ca_id].matches_suggestion
    assert any(r.code == "CBSA_RECORDS_IN_CANADA" for r in by_id[ca_id].rules)


async def test_entity_without_residency_facts_has_nothing_to_warn_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.residency_service.get_pack", lambda _code: SimpleNamespace(residency=None)
    )
    service, (my_id,) = _service("in-1", ["MY"])
    entity = (await service.for_workspace()).entities[0]
    assert entity.entity_id == my_id
    assert (entity.suggested_cells, entity.rules, entity.matches_suggestion) == ([], [], True)


async def test_workspace_hides_entities_outside_the_members_scope() -> None:
    in_id, ca_id = uuid.uuid4(), uuid.uuid4()
    service, _ = _service("in-1", ["IN", "CA"], scope=frozenset({in_id}), ids=[in_id, ca_id])
    read = await service.for_workspace()
    assert [e.entity_id for e in read.entities] == [in_id]
    assert ca_id not in {e.entity_id for e in read.entities}
