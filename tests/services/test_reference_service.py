"""ReferenceService with in-memory repositories: mapping, query normalisation, not-found."""

from __future__ import annotations

import pytest

from app.core import copy
from app.core.exceptions import NotFoundError
from app.core.reference_constants import HsLevel, PortFunction, UnitKind
from app.services.reference_service import normalise_query
from tests.services.fake_reference import fake_service


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("  nhava   sheva ", "nhava sheva"),
        ("Göteborg", "Goteborg"),
        ("Østerby", "Osterby"),
        ("INNSA", "INNSA"),
    ],
)
def test_normalise_query(raw: str | None, expected: str | None) -> None:
    assert normalise_query(raw) == expected


async def test_ports_passes_normalised_filters_and_maps_functions() -> None:
    service, fakes = fake_service()
    page = await service.ports(
        q=" Hämburg ", country="de", function=PortFunction.SEAPORT, cursor="c", limit=10
    )
    assert fakes["ports"].calls == [
        {
            "q": "Hamburg",
            "country": "DE",
            "function": PortFunction.SEAPORT,
            "cursor": "c",
            "limit": 10,
        }
    ]
    assert page.next_cursor == "next-page"
    port = page.items[0]
    assert port.functions == [PortFunction.SEAPORT, PortFunction.AIRPORT]
    assert port.latitude == pytest.approx(53.51667)


async def test_port_lookup_is_case_insensitive() -> None:
    service, _ = fake_service()
    assert (await service.port("deham")).name == "Hamburg"


async def test_unknown_port_is_not_found() -> None:
    service, _ = fake_service()
    with pytest.raises(NotFoundError) as err:
        await service.port("XXZZZ")
    assert err.value.message == copy.REFERENCE["port_not_found"]
    assert err.value.context == {"unlocode": "XXZZZ"}


async def test_units_filter_by_kind() -> None:
    service, _ = fake_service()
    assert [u.code for u in await service.units(UnitKind.LENGTH)] == ["MTR"]
    assert [u.code for u in await service.units()] == ["KGM", "MTR"]


async def test_lists_map_to_schemas() -> None:
    service, _ = fake_service()
    assert (await service.countries())[0].default_currency == "INR"
    assert (await service.currencies())[0].minor_units == 2
    assert await service.incoterms() == []
    assert await service.package_types() == []
    assert await service.container_types() == []
    assert await service.imdg_classes() == []


async def test_hs_search_maps_entries() -> None:
    service, fakes = fake_service()
    page = await service.hs(q=" spices ", level=HsLevel.HEADING, limit=5)
    assert fakes["hs"].calls == [
        {"q": "spices", "level": HsLevel.HEADING, "cursor": None, "limit": 5}
    ]
    assert page.items[0].model_dump() == {
        "level": "heading",
        "code": "0910",
        "parent_code": "09",
        "description": "Ginger, saffron and spices",
    }


async def test_tariff_without_a_repository_is_empty() -> None:
    service, _ = fake_service()
    page = await service.tariff("IN", q="2914")
    assert (page.items, page.next_cursor) == ([], None)


async def test_tariff_normalises_and_maps_rows() -> None:
    from app.models.reference import TariffLine
    from app.services.reference_service import ReferenceRepositories, ReferenceService
    from tests.services.fake_reference import FakeList

    line = TariffLine(
        country="IN",
        code="29141100",
        schedule="ITC-HS",
        hs6="291411",
        description="Acetone",
        unit="KGM",
        edition="test",
    )
    fake = FakeList([line])
    _, fakes = fake_service()
    repos = ReferenceRepositories(**{k: v for k, v in fakes.items()}, tariff=fake)  # type: ignore[arg-type]
    page = await ReferenceService(repos).tariff("in", q="  Acétone ", limit=5)
    assert fake.calls == [{"country": "IN", "q": "Acetone", "cursor": None, "limit": 5}]
    (item,) = page.items
    assert (item.formatted, item.description, item.hs6) == ("2914.11.00", "Acetone", "291411")
