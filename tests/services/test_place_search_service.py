"""Place picker merge rules (#895): own places first, ports fill the rest. Hermetic."""

from __future__ import annotations

from typing import Any, cast

from app.core.master_list_constants import EntryKind
from app.models.master_list import MasterListEntry
from app.models.reference import Port
from app.repositories.reference import PortRepository
from app.services.place_search_service import PlaceSearchService
from tests.services.fake_reference import make_port


def _entry(code: str, name: str = "Depot") -> MasterListEntry:
    return MasterListEntry(
        kind=EntryKind.PLACE.value,
        code=code,
        name=name,
        country_code="IN",
        place_kind="cfs",
        nearest_port="INNSA",
    )


class FakePorts:
    def __init__(self, ports: list[Port]) -> None:
        self.ports = ports
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kw: Any) -> tuple[list[Port], str | None]:
        self.calls.append(kw)
        return self.ports[: kw["limit"]], None


def _service(
    own: list[MasterListEntry], ports: FakePorts, seen: list[dict[str, Any]] | None = None
) -> PlaceSearchService:
    async def custom(**kw: Any) -> list[MasterListEntry]:
        if seen is not None:
            seen.append(kw)
        return own[: kw["limit"]]

    return PlaceSearchService(ports=cast(PortRepository, ports), custom=custom)


async def test_merge_custom_first_and_fill() -> None:
    ports = FakePorts([make_port("INNSA", "Nhava"), make_port("INMUN", "Mundra")])
    seen: list[dict[str, Any]] = []
    out = await _service([_entry("A-1")], ports, seen).search(q="  nha   ", country="in", limit=3)
    assert [p.code for p in out] == ["A-1", "INNSA", "INMUN"]
    first, second = out[0], out[1]
    assert (first.source.value, first.place_kind, first.nearest_port, first.functions) == (
        "custom",
        "cfs",
        "INNSA",
        [],
    )
    assert (second.source.value, second.place_kind, second.nearest_port) == ("unlocode", None, None)
    assert [f.value for f in second.functions] == ["seaport"]
    assert seen == [{"q": "nha", "country": "IN", "limit": 3}]
    assert ports.calls[0]["limit"] == 2
    assert ports.calls[0]["q"] == "nha"
    assert ports.calls[0]["country"] == "IN"


async def test_ports_skipped_when_custom_fills_limit() -> None:
    ports = FakePorts([make_port("INNSA", "Nhava")])
    out = await _service([_entry("A-1"), _entry("A-2")], ports).search(
        q=None, country=None, limit=2
    )
    assert [p.code for p in out] == ["A-1", "A-2"]
    assert ports.calls == []
