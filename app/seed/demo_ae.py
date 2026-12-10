"""#242 more demo workspaces: Gulfgate General Trading LLC (Dubai), a UAE re-exporter that buys
from India and China and re-exports to Saudi Arabia and Kenya. Built on the shared seeder in
`demo_hk`.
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

AE_ORG = "org_demo_gulfgate"
AE_SLUG = "gulfgate-trading-demo"
_D = "gulfgate-trading.example"

SURAT = "Surat Textile Mills Pvt. Ltd."
SUNRISE = "Guangzhou Sunrise Appliances Co., Ltd."
RIYADH = "Riyadh Retail Holding Co."
JEDDAH = "Jeddah Wholesale Foods Est."
NAIROBI = "Nairobi Fresh Distributors Ltd"
MOMBASA = "Mombasa Hardware Traders Ltd"
JEBEL = "Jebel Ali Freight Services LLC"
GULF_ORIENT = "Gulf Orient Lines FZE"
KHALEEJ = "Gulfgate Demo Trade Bank PJSC"

GULFGATE = SmallWorkspace(
    key="gulfgate",
    name="Gulfgate General Trading LLC",
    slug=AE_SLUG,
    org=AE_ORG,
    prefix="demo_ae_",
    country="AE",
    currency="AED",
    timezone="Asia/Dubai",
    trade_roles=(TradeRole.EXPORTER, TradeRole.IMPORTER),
    fiscal_year_start_month=1,
    direction="export",
    people=(
        PersonSpec("owner", "Hamad Rashid", f"hamad@{_D}", Role.OWNER),
        PersonSpec("ops", "Fatima Noor", f"fatima@{_D}", Role.OPS),
        PersonSpec("finance", "Rajesh Menon", f"rajesh@{_D}", Role.FINANCE),
    ),
    parties=(
        PartySpec(
            SURAT,
            ("supplier",),
            "IN",
            "suratmills-synth.example",
            ("Rohan Mehta", "rohan"),
            "USD",
            30,
        ),
        PartySpec(
            SUNRISE,
            ("supplier",),
            "CN",
            "sunriseappliances-synth.example",
            ("Wu Lan", "wulan"),
            "USD",
            30,
        ),
        PartySpec(
            RIYADH,
            ("customer",),
            "SA",
            "riyadhretail-synth.example",
            ("Khalid Anazi", "khalid"),
            "USD",
            45,
        ),
        PartySpec(
            JEDDAH,
            ("customer",),
            "SA",
            "jeddahfoods-synth.example",
            ("Salma Qahtani", "salma"),
            "USD",
            30,
        ),
        PartySpec(
            NAIROBI,
            ("customer",),
            "KE",
            "nairobifresh-synth.example",
            ("Peter Otieno", "peter"),
            "USD",
            30,
        ),
        PartySpec(
            MOMBASA,
            ("customer",),
            "KE",
            "mombasahardware-synth.example",
            ("Amina Juma", "amina"),
            "USD",
            45,
        ),
        PartySpec(
            JEBEL,
            ("freight_forwarder", "customs_broker"),
            "AE",
            "jebelalifreight-synth.example",
            ("Vikram Desai", "vikram"),
        ),
        PartySpec(GULF_ORIENT, ("shipping_line",), "AE", "gulforient-synth.example"),
        PartySpec(KHALEEJ, ("bank",), "AE", "khaleejbank-synth.example"),
    ),
    products=(
        ProductSpec(
            "GG-FABRIC",
            "Cotton poplin fabric, 58 inch",
            "textiles",
            "520811",
            "AE",
            "MTR",
            "IN",
            "1.60",
        ),
        ProductSpec(
            "GG-FAN", "Pedestal fan 16 inch", "electronics", "841451", "AE", "PCE", "CN", "14.00"
        ),
        ProductSpec(
            "GG-RICE",
            "Basmati rice, 1121 steam, 25 kg bags",
            "food",
            "100630",
            "AE",
            "KGM",
            "IN",
            "1.15",
        ),
        ProductSpec(
            "GG-KETTLE", "Electric kettle 1.7 L", "electronics", "851679", "AE", "PCE", "CN", "6.50"
        ),
        ProductSpec(
            "GG-TEA", "Black tea, CTC, 50 kg sacks", "food", "090240", "AE", "KGM", "IN", "2.20"
        ),
        ProductSpec(
            "GG-TILE",
            "Porcelain floor tiles 60x60 cm",
            "ceramics",
            "690721",
            "AE",
            "PCE",
            "CN",
            "4.75",
        ),
    ),
    orders=(
        OrderSpec("1", RIYADH, "GG-FAN", "3000", "16.50", "USD", "FOB", "Jebel Ali", "re_export"),
        OrderSpec("2", NAIROBI, "GG-RICE", "24000", "1.38", "USD", "FOB", "Jebel Ali", "re_export"),
        OrderSpec(
            "3", MOMBASA, "GG-KETTLE", "4000", "7.80", "USD", "FOB", "Jebel Ali", "re_export"
        ),
    ),
    shipments=(
        ShipmentSpec(
            "1",
            "1",
            RIYADH,
            "GG-FAN",
            "3000",
            "49500.00",
            "CN",
            "SA",
            "AEJEA",
            "SAJED",
            "FOB",
            "Jebel Ali",
            "arrived",
            -30,
            14,
            GULF_ORIENT,
            JEBEL,
            "SYN GULF ORIENT AMAL",
            "re_export",
            "Re-exported from Jebel Ali.",
        ),
        ShipmentSpec(
            "2",
            "2",
            NAIROBI,
            "GG-RICE",
            "24000",
            "33120.00",
            "IN",
            "KE",
            "AEJEA",
            "KEMBA",
            "FOB",
            "Jebel Ali",
            "at_sea",
            -8,
            16,
            GULF_ORIENT,
            JEBEL,
            "SYN GULF ORIENT SAFARI",
            "re_export",
            "Re-exported from Jebel Ali.",
        ),
        ShipmentSpec(
            "3",
            "3",
            MOMBASA,
            "GG-KETTLE",
            "4000",
            "31200.00",
            "CN",
            "KE",
            "AEJEA",
            "KEMBA",
            "FOB",
            "Jebel Ali",
            "planning",
            10,
            24,
            GULF_ORIENT,
            JEBEL,
            "SYN GULF ORIENT DHOW",
            "re_export",
            "Re-exported from Jebel Ali.",
        ),
    ),
)


class GulfgateSeeder(SmallWorkspaceSeeder):
    spec = GULFGATE


__all__ = ["GULFGATE", "GulfgateSeeder"]
