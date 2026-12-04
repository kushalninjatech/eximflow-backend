"""United Arab Emirates: what documents for imports into the UAE declare (ADR 0124, #126).

Goods imported into the UAE need their commercial invoice attested by the Ministry of Foreign
Affairs (MoFA) when they are valued at AED 10,000 or more: a fixed AED 150 fee per invoice, paid
within 14 days of completing the customs declaration, and the attestation reference entered on the
import (or import for re-export) declaration (Dubai Customs Notice 11/2022 under Cabinet Decision
38/2022 as amended by 94/2022, in force 1 Feb 2023). MoFA attests commercial invoices and
certificates of origin through eDAS 2.0 (AED 150 per invoice or certificate of origin); its FAQ adds
an AED 500 fine per invoice after the 14 days, and exempts GCC-made goods (uploaded with their
certificate of origin) and goods discharged in a free zone.

A pack's declarations print on documents its companies issue (the seller's country, ADR 0124), so
these apply to documents a UAE company issues on its imports. A foreign exporter shipping to the
UAE sees the requirement only through a destination-side required-document rule (the rule-pack
engine, `app/rules/starter/packs`), which this pack does not write.

Read on 2026-12-04 (every datum stays to verify until a UAE customs broker signs it off).
TODO(verify): MoFA attestation of import invoices and certificates of origin: the AED 10,000
threshold, the 14 days, and whether a certificate of origin must be attested on every import.
The FAQ is not consistent on the last point: one answer makes the certificate of origin upload
optional "upon the compliance requirement from the related Authority", another charges a
"Mandatory COO Payment" per declaration. So the certificate-of-origin wording says "where the
relevant authority requires it" until a broker settles it, and both declarations name the FAQ's
exemptions (GCC-made goods; goods discharged in a free zone).
"""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import DocumentDeclaration

ATTESTATION_NOTICE: Final = (
    "https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Notices/CN11_2022.pdf"
)
EDAS_SERVICE: Final = "https://www.mofa.gov.ae/en/services/edas-attestation-v2"
MOFA_FAQS: Final = "https://www.mofa.gov.ae/en/faqs"
SOURCES: Final = (ATTESTATION_NOTICE, EDAS_SERVICE, MOFA_FAQS)
VERIFY: Final = (
    "Customs broker, United Arab Emirates: confirm that a commercial invoice for goods imported "
    "into the UAE valued at AED 10,000 or more is attested by MoFA through eDAS (fee within 14 "
    "days of the customs declaration, Dubai Customs Notice 11/2022, Cabinet Decision 38/2022), "
    "that the same applies in Abu Dhabi and the other emirates, and whether the certificate of "
    "origin must be attested on every import or only where an authority asks for it."
)

DOCUMENT_DECLARATIONS: Final = (
    DocumentDeclaration(
        code="ae.ci.mofa_attestation",
        document_types=frozenset({"CI"}),
        text=(
            "Commercial invoice for import into the UAE: to be attested by the UAE Ministry of "
            "Foreign Affairs (eDAS) when the goods are valued at AED 10,000 or more, unless "
            "exempt (goods made in the GCC, or goods discharged in a free zone)."
        ),
        directions=(TradeDirection.IMPORT,),
        sources=SOURCES,
        verify=VERIFY,
    ),
    DocumentDeclaration(
        code="ae.coo.mofa_attestation",
        document_types=frozenset({"COO"}),
        text=(
            "Certificate of origin for import into the UAE: where the relevant authority requires "
            "it, to be attested by the UAE Ministry of Foreign Affairs (eDAS) with a commercial "
            "invoice for goods valued at AED 10,000 or more, unless exempt (goods made in the "
            "GCC, or goods discharged in a free zone)."
        ),
        directions=(TradeDirection.IMPORT,),
        sources=SOURCES,
        verify=VERIFY,
    ),
)
