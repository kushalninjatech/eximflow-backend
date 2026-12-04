"""United Arab Emirates: export and import declaration schemas (ADR 0098).

Customs is run per emirate: Dubai Customs through Dubai Trade / Mirsal 2, Abu Dhabi Customs through
ATLP. The customs broker (or the company) lodges the declaration under the customs client code the
emirate issued; we record what was lodged and what customs did. Nothing here files anything.

Read on 2026-12-04 (every datum stays `to_verify` until a UAE customs broker signs it off):
- GCC Common Customs Law (Oman Customs copy): art. 19 (a declaration for any goods entering or
  leaving), art. 47 (a detailed declaration on the GCC-approved forms, even for exempt goods).
- Dubai Customs Customs Policies Booklet, "Client Registration for Acquiring Customs Code": the
  client code a company clears goods under (see `registrations.py`).
- Dubai Customs on the 12-digit Integrated Customs Tariff: the implementation phases (GCC trade
  from Aug 2025; imports from free zones and customs warehouses, then from the rest of the world;
  temporary flows last), the clarification of Customs Notice 10/2025 (12 digits may not yet be used
  for free-zone in/out other than GCC, movements between or within Dubai free zones,
  transshipment, transit or local exports to the rest of the world; shipments destined for free
  zones stay on 8 digits permanently) and Customs Notice 02/2026 (8-digit codes accepted on every
  declaration until further notice).
- VAT Executive Regulation (Cabinet Decision 52/2017 as amended, FTA consolidation 09-2026):
  art. 30(4)(a), the export certificate customs issues after verifying the goods left the State
  is "Official Evidence" of an export; art. 48(1)(c), the importer gives the FTA its customs
  registration number for the import to be reverse-charged.
- Government of Dubai Media Office (17 Jul 2021): Dubai Customs' exit/entry certificates, issued
  electronically since then, used for refund claims after the cargo departs.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.ae.facts import ACCESSED, GCC_CUSTOMS_LAW, VAT_REGULATION
from app.packs.ae.registrations import CUSTOMS_POLICIES
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    DeclarationSchema,
    EventKind,
    FieldSpec,
    warn,
)
from app.packs.facts import Provenance, to_verify
from app.validators.hs import normalize_hs_code

GCC_CUSTOMS_LAW_READ: Final = (
    f"GCC Common Customs Law arts. 19, 26, 28 and 47 and its Rules of Implementation (Oman Customs "
    f"copy), accessed {ACCESSED}"
)
CUSTOMS_POLICIES_READ: Final = (
    f"Dubai Customs Customs Policies Booklet, Client Registration for Acquiring Customs Code, "
    f"accessed {ACCESSED}"
)
TARIFF_PHASES: Final = (
    "https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Documents/"
    "12-digits-HS-Codes-Implementation-phasis.pdf"
)
TARIFF_PHASES_READ: Final = (
    f"Dubai Customs, phases of implementing the Integrated Customs Tariff (12 digit), "
    f"accessed {ACCESSED}"
)
TARIFF_CLARIFICATION: Final = (
    "https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Documents/"
    "CompliancewithCustomsNotice102025.pdf"
)
TARIFF_CLARIFICATION_READ: Final = (
    f"Dubai Customs, compliance with Customs Notice 10/2025 (flows that keep 8-digit codes), "
    f"accessed {ACCESSED}"
)
TARIFF_FLEXIBILITY: Final = (
    "https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Notices/CN2_2026.pdf"
)
TARIFF_FLEXIBILITY_READ: Final = (
    f"Dubai Customs Customs Notice 02/2026 (8-digit codes accepted until further notice, issued "
    f"30 Jan 2026), accessed {ACCESSED}"
)
VAT_REGULATION_READ: Final = (
    f"VAT Executive Regulation (Cabinet Decision 52/2017 as amended to Cabinet Decision 149/2026) "
    f"arts. 30 and 48, accessed {ACCESSED}"
)
EXIT_CERTIFICATES: Final = (
    "https://mediaoffice.ae/en/news/2021/july/17-07/dubai-customs-and-dp-world"
)
EXIT_CERTIFICATES_READ: Final = (
    f"Government of Dubai Media Office, Dubai Customs and DP World automate exit/entry "
    f"certificates (17 Jul 2021), accessed {ACCESSED}"
)

# What each datum rests on (TICKET_STANDARD §10, ADR 0230). The register entries AE-DECLARATION-*
# and AE-GCC-TARIFF-DIGITS in docs/reference/verify_register.yaml carry the same items.
PROVENANCE: Final[dict[str, Provenance]] = {
    "declarations": to_verify(
        GCC_CUSTOMS_LAW,
        GCC_CUSTOMS_LAW_READ,
        what=(
            "Customs broker (UAE): every export and import is declared on a detailed customs "
            "declaration (Mirsal 2 in Dubai, ATLP in Abu Dhabi) whose number is kept as issued, "
            "with no shape check."
        ),
    ),
    "customs_client_code": to_verify(
        CUSTOMS_POLICIES,
        CUSTOMS_POLICIES_READ,
        VAT_REGULATION,
        VAT_REGULATION_READ,
        what=(
            "Customs broker (UAE): an export or import declaration is lodged under the customs "
            "client code the clearing emirate issued (required on both), and the code is kept as "
            "issued (no published shape)."
        ),
    ),
    "tariff_digits": to_verify(
        TARIFF_PHASES,
        TARIFF_PHASES_READ,
        TARIFF_CLARIFICATION,
        TARIFF_CLARIFICATION_READ,
        TARIFF_FLEXIBILITY,
        TARIFF_FLEXIBILITY_READ,
        what=(
            "Customs broker (UAE): tariff lines are 12 digits (Integrated Customs Tariff) or 8; "
            "8 digits are accepted on every declaration until further notice (Customs Notice "
            "02/2026), and free-zone declarations keep 8 digits permanently; Abu Dhabi follows the "
            "same phases."
        ),
    ),
    "exit_certificate": to_verify(
        EXIT_CERTIFICATES,
        EXIT_CERTIFICATES_READ,
        VAT_REGULATION,
        VAT_REGULATION_READ,
        what=(
            "Customs broker (UAE): customs issues an exit (export) certificate with its own number "
            "once it has verified the goods left the State, and that certificate marks the export "
            "as exited (VAT Executive Regulation art. 30(4)(a) official evidence)."
        ),
    ),
    "importer_trn": to_verify(
        VAT_REGULATION,
        VAT_REGULATION_READ,
        what=(
            "Customs broker (UAE): the importer's TRN goes on the import declaration when the "
            "importer is registered for VAT (reverse charge, art. 48), and is left out when not."
        ),
    ),
}

# --------------------------------------------------------------------------------------------
# Tariff digits. The Integrated Customs Tariff (12 digits: 6 HS + 2 GCC + 4 national) is phased
# in by flow; Customs Notice 02/2026 keeps 8-digit codes accepted on every declaration until
# further notice, and free-zone declarations keep 8 digits permanently. The pack's schedule takes
# both lengths (`TariffSchedule.import_digits`); an 8-digit line on a declaration that isn't a
# free-zone one is a warning, not an error, so a declaration Dubai Customs accepts is never refused.
# TODO(verify): whether a later Dubai or Abu Dhabi customs notice ends the 8-digit flexibility, or
# whether Abu Dhabi (ATLP) follows Dubai's phases and free-zone exemption.
LEGACY_DIGITS: Final = 8


def _is_free_zone(d: DeclarationInput) -> bool:
    return d.data.get("free_zone") is True


def tariff_digits(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    """An 8-digit line outside a free-zone declaration: accepted, with a warning naming the
    12-digit Integrated Customs Tariff."""
    if _is_free_zone(d):
        return
    for line in d.lines:
        if line.tariff_code and len(normalize_hs_code(line.tariff_code)) == LEGACY_DIGITS:
            yield warn(
                f"lines.{line.line_no}.tariff_code",
                "tariff_code_8_digits",
                "8-digit tariff code: customs accepts it until further notice, but the 12-digit "
                "Integrated Customs Tariff code applies to GCC trade and to imports. Exports to "
                "the rest of the world and free-zone declarations keep 8 digits; check with your "
                "customs broker.",
            )


def _trn(raw: str) -> tuple[str | None, str | None]:
    # Local import: `pack.py` imports this module, and the TRN validator lives there.
    from app.packs.ae.pack import validate_trn

    result = validate_trn(raw)
    return (result.value, None) if result.ok else (None, result.message)


# The emirate's customs client code (Dubai) or customs registration number (Abu Dhabi), as issued.
# TODO(verify): every export and import declaration carries the clearing emirate's client code.
CUSTOMS_CLIENT_CODE: Final = FieldSpec(
    "customs_client_code",
    "Customs client code",
    FieldKind.TEXT,
    required=True,
    hint="the code the clearing emirate's customs issued (Dubai Trade, ATLP)",
    max_length=40,
)
FREE_ZONE: Final = FieldSpec(
    "free_zone",
    "Free zone declaration",
    FieldKind.BOOL,
    hint="goods into, out of or between free zones (8-digit tariff codes)",
)

EXPORT_FIELDS: Final = (
    CUSTOMS_CLIENT_CODE,
    FieldSpec(
        "exit_point",
        "Exit point",
        FieldKind.TEXT,
        hint="the port, airport or land border the goods leave from",
        max_length=100,
    ),
    FREE_ZONE,
)
EXPORT_LINE_FIELDS: Final = (FieldSpec("net_mass_kg", "Net mass (kg)", FieldKind.DECIMAL),)

# TODO(verify): the importer's TRN on an import declaration, left out when not VAT-registered.
IMPORT_FIELDS: Final = (
    CUSTOMS_CLIENT_CODE,
    FieldSpec(
        "importer_trn",
        "Importer TRN",
        FieldKind.TEXT,
        hint="15 digits; leave empty if the importer isn't registered for VAT",
        max_length=20,
        normalise=_trn,
    ),
    FREE_ZONE,
)
IMPORT_LINE_FIELDS: Final = (FieldSpec("customs_value", "Customs value (CIF)", FieldKind.DECIMAL),)

AMENDMENT: Final = EventKind(
    "amendment", "Declaration amended", CustomsEffect.AMENDED, "Amendment reference"
)

EXPORT_DECLARATION: Final = DeclarationSchema(
    number_label="Declaration number",
    # TODO(verify): the shape of a Mirsal 2 / ATLP declaration number; kept as issued.
    value_basis="FOB",
    fields=EXPORT_FIELDS,
    line_fields=EXPORT_LINE_FIELDS,
    events=(
        EventKind("cleared", "Cleared by customs", CustomsEffect.CLEARED),
        # TODO(verify): customs' exit certificate, with its number, marks the export as exited.
        EventKind(
            "exit_certificate",
            "Exit certificate issued",
            CustomsEffect.EXITED,
            ref_label="Exit certificate no.",
            ref_required=True,
        ),
        AMENDMENT,
    ),
    rules=(tariff_digits,),
    notes=(
        "Your customs broker lodges the export declaration in Mirsal 2 (Dubai) or ATLP (Abu "
        "Dhabi) under your customs client code; record its number and date here, then the "
        "clearance and the exit certificate.",
        "The exit certificate customs issues once the goods have left is official evidence of "
        "the export for VAT: keep it with the invoice.",
    ),
)

IMPORT_DECLARATION: Final = DeclarationSchema(
    number_label="Declaration number",
    value_basis="CIF",
    value_basis_label="Customs value (CIF)",
    fields=IMPORT_FIELDS,
    line_fields=IMPORT_LINE_FIELDS,
    events=(EventKind("cleared", "Cleared by customs", CustomsEffect.CLEARED), AMENDMENT),
    rules=(tariff_digits,),
    notes=(
        "Customs duty is charged on the CIF value; import VAT of 5% on the value plus duty is "
        "paid to customs, or reverse-charged on the VAT return by a registered importer who "
        "gives the FTA its customs client code.",
    ),
)
