"""European Union: the statements on origin an EU registered exporter makes on its invoice for an
FTA partner (#685, ADR 0713 "REX statements on origin").

`eu_origin_forms(destination_iso2)` lists only self-certified statements: the agreement's
official text with `{REX}` (the exporting entity's REX number, the EU's "exporter reference" in
these agreements) and `{CRITERION}` (the lines' origin criteria), for partners whose text carries
an origin criterion and whose agreement is in force on today's date. Certificates EU chambers
issue are not listed here, so for every other partner the core keeps accepting any named form.

Every datum was read on an official source (URL and read date in `sources`) and is
`verified=False` until a customs broker checks it (register entries `EU-REX-*`).

Not loaded (ADR 0713): EU-Canada CETA, EU-Vietnam FTA, EU-UK TCA and EU-Singapore FTA, whose
statement or origin declaration texts (read on Irish Revenue's Appendix 2) carry no origin
criterion while a self-certified form must list its criteria; EU-New Zealand FTA (its text
couldn't be read on EUR-Lex on the read date). Northern Ireland (XI) exporters resolve to this
pack but get none of these statements (`NOT_EU_ORIGIN`).
"""

from __future__ import annotations

from datetime import date
from typing import Final

from app.core import clock
from app.packs.origin import OriginFormSpec, OriginKind

_READ: Final = "read 2026-12-10"

REVENUE_APPENDIX_2: Final = (
    "https://www.revenue.ie/en/tax-professionals/tdm/customs/origin/"
    "preferential-origin-appendix-2-20211203124225.pdf "
    f"({_READ}; Irish Revenue, Customs Manual on Preferential Origin, Appendix 2 (December "
    "2021), Annex VIII: EU/Japan EPA statement on origin, note 2 'For the European Union exporter "
    "this will be the Registered Exporters (REX) number', note 4 origin criteria codes A, B, C "
    "with 1-4, D, E)"
)
REX_PAGE: Final = (
    "https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/"
    f"registered-exporter-rex-system_en ({_READ}; European Commission, REX system)"
)

# TODO(verify): EU-REX-JP the EU-Japan EPA statement on origin (wording, criteria, start date).
REX_JP: Final = OriginFormSpec(
    code="REX-JP",
    name="Statement on origin (REX), EU-Japan EPA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="EU-JP-EPA",
    issuing_body_kind="the exporter (registered in REX)",
    verified=False,
    criteria=("A", "B", "C1", "C2", "C3", "C4", "D", "E"),
    declaration=(
        "The exporter of the products covered by this document (Exporter Reference Number {REX}) "
        "declares that, except where otherwise clearly indicated, these products are of European "
        "Union preferential origin. Origin criteria used: {CRITERION}"
    ),
    self_certified=True,
    sources=(REVENUE_APPENDIX_2, REX_PAGE),
    verify="Annex 3-D wording as Irish Revenue transcribes it (EUR-Lex couldn't be read on the "
    "read date); the optional period, place and date lines are left out (the invoice carries the "
    "date). In force from 1 February 2019.",
)

# Each statement with the partner countries it is offered for and the agreement's start.
_STATEMENTS: Final[tuple[tuple[OriginFormSpec, frozenset[str], date], ...]] = (
    (REX_JP, frozenset({"JP"}), date(2019, 2, 1)),
)
ORIGIN_FORMS: Final = {spec.code: spec for spec, _, _ in _STATEMENTS}


# Exporting territories the EU pack serves whose goods aren't of EU origin under these
# agreements: Northern Ireland (XI) is in the UK's customs territory, outside the EU-Japan EPA.
NOT_EU_ORIGIN: Final = frozenset({"XI"})


def eu_origin_forms(
    destination_iso2: str, *, exporting_iso2: str | None = None
) -> tuple[OriginFormSpec, ...]:
    """The statements on origin an EU exporter may make, shipping to `destination_iso2`; none
    for an exporting territory in `NOT_EU_ORIGIN`."""
    if (exporting_iso2 or "").strip().upper() in NOT_EU_ORIGIN:
        return ()
    destination = destination_iso2.strip().upper()
    today = clock.now().date()
    return tuple(
        spec for spec, partners, start in _STATEMENTS if destination in partners and start <= today
    )
