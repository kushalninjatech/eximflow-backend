"""United Arab Emirates: company registrations beyond the TRN (ADR 0078).

- Customs client code: customs is run per emirate, so a company holds one code per emirate it
  clears goods in (Dubai: Dubai Customs through Dubai Trade / Mirsal 2; Abu Dhabi: Abu Dhabi
  Customs through ATLP, its "customs registration number", issued by the "Create Customs
  Profile" service). The emirate is the registration's `scope`, as its ISO 3166-2 code
  (`EMIRATES`). The scope is a hint only: `RegistrationType` has no scope vocabulary, so nothing
  refuses a code without a scope or with an unknown one ("Dubai"); `EMIRATES` documents the
  values the hint asks for. Dubai Customs' client registration policy:
  the code is issued against a valid licence, is valid as long as that licence and expires
  with it, is suspended if not renewed within 60 days of expiry, and is suspended after six
  months without a customs transaction (Customs Policies Booklet, "Client Registration for
  Acquiring Customs Code", arts. 2(d), 5(b)-(c), 6(b)-(c)). No emirate publishes the code's
  shape: kept as issued (free text).
  TODO(verify): the shape of a Dubai client code (secondary sources say "AE-" + 7 digits) and of
  an Abu Dhabi customs registration number, and that Abu Dhabi codes also expire with the licence.
- Trade licence: issued by the emirate's economic department (Dubai DET, Abu Dhabi ADDED, Ajman
  DED...) or by a free-zone authority; a company may hold several (mainland and free zone) and
  each is renewed, usually every year. Numbers are issuer-specific (free text).
  TODO(verify): no federal licence-number shape; one licence per issuer or several.

Sources: `SOURCES` below, all accessed 2026-12-04.
"""

from __future__ import annotations

from typing import Final

from app.packs.base import RegistrationType

CUSTOMS_POLICIES: Final = (
    "https://www.dubaicustoms.gov.ae/en/OpenData/Publications/Customs_Policies_Booklet_EN.pdf"
)
# Abu Dhabi Customs' "Create Customs Profile" service (customs registration number), on TAMM,
# linked from adcustoms.gov.ae.
AD_CUSTOMS: Final = (
    "https://www.tamm.abudhabi/en/life-events/business/Manage-your-Business/Import-Export/"
    "IssuingImporterNumberRequest"
)
AD_LICENSING: Final = (
    "https://added.gov.ae/en/set-up/establish-your-business/licensing-requirements"
)
DDA_RENEWAL: Final = "https://dda.gov.ae/registration-licensing/existing-businesses/license-renewal"
AJMAN_RENEWAL: Final = (
    "https://www.ajmanded.ae/en/services/services-directory/existing-investor/renew-trade-license"
)
ISO_3166_2_AE: Final = "https://www.iso.org/obp/ui/#iso:code:3166:AE"
SOURCES: Final = (
    CUSTOMS_POLICIES,
    AD_CUSTOMS,
    AD_LICENSING,
    DDA_RENEWAL,
    AJMAN_RENEWAL,
    ISO_3166_2_AE,
)

# The seven emirates (ISO 3166-2:AE): the `scope` the customs client code's hint asks for (not
# enforced: see the module docstring).
EMIRATES: Final = {
    "AE-AZ": "Abu Dhabi",
    "AE-AJ": "Ajman",
    "AE-DU": "Dubai",
    "AE-FU": "Fujairah",
    "AE-RK": "Ras Al Khaimah",
    "AE-SH": "Sharjah",
    "AE-UQ": "Umm Al Quwain",
}

CUSTOMS_CLIENT_CODE: Final = RegistrationType(
    "CUSTOMS_CLIENT_CODE",
    "Customs client code (per emirate)",
    hint=(
        "as issued by the emirate's customs (Dubai Trade / Mirsal 2, Abu Dhabi ATLP); one per "
        "emirate, with the emirate as its scope (e.g. AE-DU, AE-AZ); expires with the licence"
    ),
    expires=True,
    multiple=True,
)

TRADE_LICENCE: Final = RegistrationType(
    "TRADE_LICENCE",
    "Trade licence (DED or free-zone authority)",
    hint="licence number as issued by the economic department or free-zone authority",
    expires=True,
    multiple=True,
)

REGISTRATIONS: Final = (CUSTOMS_CLIENT_CODE, TRADE_LICENCE)
