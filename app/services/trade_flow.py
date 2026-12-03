"""Trade flow rules the core enforces (ADR 0301). Pure: no database, no country knowledge.

- `ensure_trade_flow_countries`: a re-export's goods come from outside the home country; a
  transshipment's and a merchant (third-country) trade's goods also go to a destination outside
  it. A shipment without an origin is treated as leaving from home (the rule engine does the
  same for exports), so these flows must name their origin.
- `home_declaration_required`: whether the home-country customs declaration requirement stays
  on a shipment. The home pack answers through `CountryPack.declaration_for`; `direct` is always
  today's behaviour.
- `without_home_declaration`: the rule engine's required documents with the home-country
  declaration removed when the pack says the flow needs none.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from app.core import copy
from app.core.constants import (
    FOREIGN_DESTINATION_FLOWS,
    FOREIGN_ORIGIN_FLOWS,
    TradeDirection,
    TradeFlow,
)
from app.core.exceptions import UnprocessableError
from app.packs.base import CountryPack

# The `_global` rule pack's home-country declaration requirements (`global.export_declaration`,
# `global.import_declaration`): document type codes, not a jurisdiction.
HOME_DECLARATION_DOCUMENTS: Final[Mapping[TradeDirection, str]] = {
    TradeDirection.EXPORT: "EXPORT_DECL",
    TradeDirection.IMPORT: "IMPORT_DECL",
}


def _same(country: str | None, home: str | None) -> bool:
    return country is not None and home is not None and country.upper() == home.upper()


def trade_flow_countries_ok(
    flow: TradeFlow, *, origin: str | None, destination: str | None, home: str | None
) -> bool:
    """True when the origin and destination suit the flow for a company based in `home`."""
    if flow in FOREIGN_ORIGIN_FLOWS and (origin is None or _same(origin, home)):
        return False
    return not (flow in FOREIGN_DESTINATION_FLOWS and _same(destination, home))


def ensure_trade_flow_countries(
    flow: TradeFlow, *, origin: str | None, destination: str | None, home: str | None
) -> None:
    """422 `trade_flow_countries` when they don't."""
    if not trade_flow_countries_ok(flow, origin=origin, destination=destination, home=home):
        raise UnprocessableError(
            copy.TRADE_FLOW["countries"],
            details={"code": "trade_flow_countries", "trade_flow": flow.value},
        )


def home_declaration_required(
    pack: CountryPack, direction: TradeDirection, flow: TradeFlow
) -> bool:
    """Whether the home country takes a customs declaration for goods moving this way. A pack
    that names no declaration for the direction yet says nothing (ADR 0230): `re_export` then
    stays like `direct`, as for every pack that does name one."""
    if flow is TradeFlow.DIRECT:
        return True
    if flow is TradeFlow.RE_EXPORT and not pack.declarations_for(direction):
        return True
    return pack.declaration_for(direction, flow) is not None


def without_home_declaration[V](
    wanted: Mapping[str, V], pack: CountryPack, direction: TradeDirection, flow: TradeFlow
) -> dict[str, V]:
    """`wanted` (document type code -> requirement) without the home-country declaration when
    the home pack says the flow needs none; unchanged otherwise."""
    if home_declaration_required(pack, direction, flow):
        return dict(wanted)
    code = HOME_DECLARATION_DOCUMENTS[direction]
    return {k: v for k, v in wanted.items() if k != code}
