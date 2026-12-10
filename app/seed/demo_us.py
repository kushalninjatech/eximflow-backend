"""#242 more demo workspaces: Lakeshore Industrial Supply Inc. (Chicago), a US importer of
industrial goods from India, China and Mexico. Built on the shared seeder in `demo_hk`.
"""

from __future__ import annotations

from app.core.constants import Role, TradeRole
from app.seed.demo_hk import (
    OrderSpec,
    PartySpec,
    PersonSpec,
    ProductSpec,
    ShipmentSpec,
    SmallWorkspace,
    SmallWorkspaceSeeder,
)

US_ORG = "org_demo_lakeshore"
US_SLUG = "lakeshore-industrial-demo"
_D = "lakeshore-supply.example"

# The Indian supplier shares its name with Meridian's and Nordhafen's: tenant isolation.
GUJARAT = "Gujarat Solvents Pvt. Ltd."
NINGBO = "Ningbo Fastener Manufacturing Co., Ltd."
MONTERREY = "Monterrey Industrial Valves S.A. de C.V."
WINDY = "Windy City Customs Brokers Inc."
GREAT_LAKES = "Great Lakes Freight Forwarding Inc."
ATLANTIC_LINE = "Lakemark Demo Shipping Lines Ltd"
PRAIRIE = "Northlake Demo Bank N.A."
MIDWEST = "Midwest Machinery Distributors Inc."
OHIO = "Ohio Valley Fluid Power Inc."
LAKEFRONT = "Lakefront Contractors Supply Inc."

LAKESHORE = SmallWorkspace(
    key="lakeshore",
    name="Lakeshore Industrial Supply Inc.",
    slug=US_SLUG,
    org=US_ORG,
    prefix="demo_us_",
    country="US",
    currency="USD",
    timezone="America/Chicago",
    trade_roles=(TradeRole.IMPORTER,),
    fiscal_year_start_month=1,
    direction="import",
    people=(
        PersonSpec("owner", "Grace Holloway", f"grace@{_D}", Role.OWNER),
        PersonSpec("ops", "Marcus Bell", f"marcus@{_D}", Role.OPS),
        PersonSpec("finance", "Elena Ruiz", f"elena@{_D}", Role.FINANCE),
    ),
    parties=(
        PartySpec(
            GUJARAT,
            ("supplier",),
            "IN",
            "gujaratsolvents-synth.example",
            ("Hitesh Patel", "hitesh"),
            "USD",
            30,
        ),
        PartySpec(
            NINGBO,
            ("supplier",),
            "CN",
            "ningbofastener-synth.example",
            ("Chen Yu", "chenyu"),
            "USD",
            30,
        ),
        PartySpec(
            MONTERREY,
            ("supplier",),
            "MX",
            "monterreyvalves-synth.example",
            ("Sofia Garza", "sofia"),
            "USD",
            45,
        ),
        PartySpec(
            WINDY,
            ("customs_broker",),
            "US",
            "windycitybrokers-synth.example",
            ("Frank Dolan", "frank"),
        ),
        PartySpec(
            GREAT_LAKES,
            ("freight_forwarder",),
            "US",
            "greatlakesfreight-synth.example",
            ("Nina Kowalski", "nina"),
        ),
        PartySpec(ATLANTIC_LINE, ("shipping_line",), "US", "lakemarkshipping-synth.example"),
        PartySpec(PRAIRIE, ("bank",), "US", "northlakebank-synth.example"),
        PartySpec(
            MIDWEST,
            ("customer",),
            "US",
            "midwestmachinery-synth.example",
            ("Dale Hooper", "dale"),
            "USD",
            30,
            "150000",
        ),
        PartySpec(
            OHIO,
            ("customer",),
            "US",
            "ohiovalleyfluid-synth.example",
            ("Karen Lindqvist", "karen"),
            "USD",
            45,
            "90000",
        ),
        PartySpec(
            LAKEFRONT,
            ("customer",),
            "US",
            "lakefrontcontractors-synth.example",
            ("Tom Abernathy", "tom"),
            "USD",
            30,
            "60000",
        ),
    ),
    products=(
        ProductSpec(
            "LS-BOLT-HEX",
            "Hex head bolts, zinc plated steel",
            "engineering",
            "731815",
            "US",
            "KGM",
            "CN",
            "1.85",
        ),
        ProductSpec(
            "LS-VALVE-BALL",
            "Ball valve, brass, 1 inch",
            "engineering",
            "848180",
            "US",
            "PCE",
            "MX",
            "14.50",
        ),
        ProductSpec(
            "LS-FLANGE-SS",
            "Stainless steel pipe flange",
            "engineering",
            "730791",
            "US",
            "KGM",
            "CN",
            "4.20",
        ),
        ProductSpec(
            "LS-IPA",
            "Isopropyl alcohol 99% technical grade",
            "chemicals",
            "290512",
            "US",
            "KGM",
            "IN",
            "0.95",
        ),
        ProductSpec(
            "LS-GASKET",
            "Spiral wound gasket set",
            "engineering",
            "848490",
            "US",
            "PCE",
            "MX",
            "3.10",
        ),
        ProductSpec(
            "LS-FITTING",
            "Cast iron pipe fittings",
            "engineering",
            "730719",
            "US",
            "KGM",
            "IN",
            "2.30",
        ),
    ),
    orders=(
        OrderSpec("1", NINGBO, "LS-BOLT-HEX", "20000", "1.85", "USD", "FOB", "Ningbo"),
        OrderSpec("2", GUJARAT, "LS-IPA", "16000", "0.95", "USD", "FOB", "Mundra"),
        OrderSpec("3", MONTERREY, "LS-VALVE-BALL", "2500", "14.50", "USD", "FCA", "Monterrey"),
    ),
    shipments=(
        ShipmentSpec(
            "1",
            None,
            NINGBO,
            "LS-BOLT-HEX",
            "20000",
            "37000.00",
            "CN",
            "US",
            "CNNBO",
            "USLAX",
            "FOB",
            "Ningbo",
            "planning",
            12,
            28,
            ATLANTIC_LINE,
            GREAT_LAKES,
            "SYN ATLANTIC VOYAGER",
        ),
        ShipmentSpec(
            "2",
            None,
            GUJARAT,
            "LS-IPA",
            "16000",
            "15200.00",
            "IN",
            "US",
            "INMUN",
            "USNYC",
            "FOB",
            "Mundra",
            "at_sea",
            -11,
            34,
            ATLANTIC_LINE,
            GREAT_LAKES,
            "SYN ATLANTIC CONCORD",
        ),
        ShipmentSpec(
            "3",
            None,
            MONTERREY,
            "LS-VALVE-BALL",
            "2500",
            "36250.00",
            "MX",
            "US",
            "MXVER",
            "USHOU",
            "FCA",
            "Monterrey",
            "arrived",
            -20,
            9,
            ATLANTIC_LINE,
            GREAT_LAKES,
            "SYN ATLANTIC GULFSTREAM",
        ),
    ),
)


class LakeshoreSeeder(SmallWorkspaceSeeder):
    spec = LAKESHORE


__all__ = ["LAKESHORE", "LakeshoreSeeder"]
