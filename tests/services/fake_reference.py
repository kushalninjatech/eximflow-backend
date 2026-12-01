"""In-memory stand-ins for the reference repositories (hermetic service and API tests)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from app.core.reference_constants import HsLevel, PortFunction, UnitKind
from app.models.reference import Country, Currency, Port, Unit
from app.repositories.reference import HsEntry
from app.services.reference_service import ReferenceRepositories, ReferenceService


def make_port(code: str, name: str, *, seaport: bool = True, airport: bool = False) -> Port:
    return Port(
        unlocode=code,
        name=name,
        name_ascii=name,
        country_code=code[:2],
        subdivision=None,
        function_code="1--4----" if airport else "1-------",
        is_seaport=seaport,
        is_rail=False,
        is_road=False,
        is_airport=airport,
        is_icd=False,
        iata_code=None,
        status="AI",
        latitude=Decimal("53.51667"),
        longitude=Decimal("9.93333"),
        coordinates_source="unlocode",
    )


class FakeList:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.calls: list[dict[str, Any]] = []

    async def list_all(self) -> list[Any]:
        return self.rows

    async def list_by_kind(self, kind: UnitKind | None) -> list[Any]:
        self.calls.append({"kind": kind})
        return [r for r in self.rows if kind is None or r.kind == kind.value]

    async def get_by_code(self, code: str) -> Any:
        return next((r for r in self.rows if r.unlocode == code), None)

    async def search(self, **kwargs: Any) -> tuple[list[Any], str | None]:
        self.calls.append(kwargs)
        return self.rows, "next-page"


def fake_service() -> tuple[ReferenceService, dict[str, FakeList]]:
    fakes = {
        "countries": FakeList(
            [
                Country(
                    iso2="IN",
                    iso3="IND",
                    numeric="356",
                    name="India",
                    region="Asia",
                    subregion="Southern Asia",
                    default_currency="INR",
                    eu_member=False,
                    phone_prefix="+91",
                )
            ]
        ),
        "currencies": FakeList(
            [Currency(code="USD", numeric="840", name="US Dollar", minor_units=2)]
        ),
        "ports": FakeList([make_port("DEHAM", "Hamburg", airport=True)]),
        "incoterms": FakeList([]),
        "units": FakeList(
            [
                Unit(
                    code="KGM",
                    name="kilogram",
                    symbol="kg",
                    kind="weight",
                    factor_to_base=Decimal("1"),
                    is_base=True,
                ),
                Unit(
                    code="MTR",
                    name="metre",
                    symbol="m",
                    kind="length",
                    factor_to_base=Decimal("1"),
                    is_base=True,
                ),
            ]
        ),
        "package_types": FakeList([]),
        "container_types": FakeList([]),
        "imdg_classes": FakeList([]),
        "hs": FakeList([HsEntry(HsLevel.HEADING, "0910", "09", "Ginger, saffron and spices")]),
    }
    repos = ReferenceRepositories(**cast(dict[str, Any], fakes))
    return ReferenceService(repos), fakes


__all__ = ["PortFunction", "fake_service", "make_port"]
