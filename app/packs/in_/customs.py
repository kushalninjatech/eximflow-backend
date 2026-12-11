"""India: shipping bill and bill of entry schemas (ADR 0098).

Filed by the customs broker (CHA) on ICEGATE; we record what was filed and what customs did:
LEO (Let Export Order: the goods may be loaded), EGM (Export General Manifest, filed by the
shipping line or its agent after the vessel sails; IGST refunds wait for it) and out of charge
(imports). Nothing here files anything.

Checked on 2026-12-01: ICEGATE status enquiries take port code (6 characters, e.g. INNSA1) +
shipping bill number + date; exports go either on payment of IGST (refund claimed later) or under
bond / LUT without IGST (GST Council export booklet); the RoDTEP claim is a Y/N per item and the
scheme code is per item (customs orders on scheme-code conversions: 00 free, 03 advance
authorisation, 19 drawback, 41 drawback with advance authorisation, 60 drawback with RoSCTL).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal
from typing import Final

from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.base import PackParameter
from app.packs.customs import (
    DeclarationInput,
    DeclarationIssue,
    DeclarationSchema,
    EventKind,
    FieldSpec,
    FieldValue,
    error,
    warn,
)
from app.packs.in_.registrations import validate_ad_code, validate_lut_arn
from app.packs.in_.tax_ids import validate_gstin, validate_iec
from app.validators.result import Result

# Ports and ICDs: UN/LOCODE (IN + 3 letters) + one character (INNSA1 Nhava Sheva, INMAA1 Chennai).
# TODO(verify): the full CBIC port code list; some ICD codes may not follow the 5 + 1 shape.
PORT_CODE: Final = r"IN[A-Z]{3}[0-9A-Z]"
# TODO(verify): shipping bill numbers are digits; seven is the usual length on ICEGATE today.
SB_NUMBER: Final = r"\d{1,10}"
SB_NUMBER_USUAL: Final = r"\d{7}"
BOE_NUMBER: Final = r"\d{1,10}"
BOE_NUMBER_USUAL: Final = r"\d{7}"

# Item scheme codes (ICES). TODO(verify): the complete current list from the ICES user manual;
# codes outside this list are accepted with a warning.
SCHEME_CODES: Final[dict[str, str]] = {
    "00": "Free shipping bill",
    "03": "Advance authorisation",
    "19": "Drawback",
    "41": "Drawback and advance authorisation",
    "60": "Drawback and RoSCTL",
}
DRAWBACK_SCHEMES: Final = frozenset({"19", "41", "60"})
LICENCE_SCHEMES: Final = frozenset({"03", "41"})

LICENCE_TYPES: Final = (
    ("AA", "Advance authorisation"),
    ("EPCG", "EPCG authorisation"),
    ("DFIA", "Duty-free import authorisation"),
)

CUSTOMS_ACT_2022: Final = (
    "https://taxinformation.cbic.gov.in/content/html/tax_repository/customs/acts/1962_custom_act/"
    "documents/Customs_Act__1962_30-March-2022.html"
)

# TODO(verify): courier export value cap. CBIC Circular 17/2026-Customs (31.03.2026) says the cap
# (Rs. 10 lakh) is removed from 1 April 2026 by Notification 33/2026-Customs (N.T.); no cap is
# published as a parameter until a customs broker confirms it.

# Customs Act s.25(6) (the ticket said s.25(7); CBIC's text numbers it (6)), inserted w.e.f.
# 14-05-2003 by Act 32 of 2003.
CUSTOMS_PARAMETERS: Final = (
    PackParameter(
        key="customs_duty_waiver_max",
        label="Duty not collected when the duty on a bill of entry is at most this amount",
        value="100",
        unit="INR",
        sources=(CUSTOMS_ACT_2022,),
        effective_from=date(2003, 5, 14),
        applies_to="Bill of entry duty (Customs Act s.25(6))",
        verify=(
            'Confirm the wording of s.25(6) ("no duty shall be collected if the amount of duty '
            'leviable is equal to, or less than, one hundred rupees"), that Rs 100 is still the '
            "amount after the Finance Acts since 2022 (CBIC's consolidated text is of 30-03-2022), "
            "since when it applies (sub-section inserted w.e.f. 14-05-2003), and whether it is "
            "per bill of entry or per item."
        ),
    ),
)


def _normaliser(
    validator: Callable[[str], Result[str]],
) -> Callable[[str], tuple[str | None, str | None]]:
    def run(raw: str) -> tuple[str | None, str | None]:
        result = validator(raw)
        return (result.value, None) if result.ok else (None, result.message)

    return run


SB_FIELDS: Final = (
    # TODO(verify): kinds of shipping bill against the Shipping Bill and Bill of Export (Forms)
    # Regulations, 2017 (as amended in 2019).
    FieldSpec(
        "sb_type",
        "Shipping bill type",
        FieldKind.CHOICE,
        required=True,
        choices=(
            ("free", "Free"),
            ("dutiable", "Dutiable"),
            ("drawback", "Drawback"),
            ("ex_bond", "Ex-bond"),
        ),
    ),
    FieldSpec(
        "igst_status",
        "IGST",
        FieldKind.CHOICE,
        required=True,
        choices=(
            ("lut", "Under LUT, without IGST"),
            ("bond", "Under bond, without IGST"),
            ("igst_paid", "On payment of IGST"),
            ("not_applicable", "Not applicable (non-GST goods)"),
        ),
    ),
    FieldSpec(
        "lut_arn",
        "LUT ARN",
        FieldKind.TEXT,
        hint="15 characters, starting with two letters",
        normalise=_normaliser(validate_lut_arn),
    ),
    FieldSpec("igst_amount", "IGST paid (INR)", FieldKind.DECIMAL),
    FieldSpec(
        "ad_code",
        "AD code",
        FieldKind.TEXT,
        hint="14 digits",
        normalise=_normaliser(validate_ad_code),
    ),
    FieldSpec(
        "iec",
        "IEC",
        FieldKind.TEXT,
        hint="10 characters",
        normalise=_normaliser(validate_iec),
    ),
    FieldSpec(
        "gstin",
        "GSTIN",
        FieldKind.TEXT,
        hint="15 characters",
        normalise=_normaliser(validate_gstin),
    ),
)

SB_LINE_FIELDS: Final = (
    FieldSpec("scheme_code", "Scheme code", FieldKind.TEXT, pattern=r"\d{2}", hint="two digits"),
    FieldSpec("rodtep", "RoDTEP claimed", FieldKind.BOOL),
    FieldSpec("drawback", "Drawback claimed", FieldKind.BOOL),
    FieldSpec(
        "drawback_serial_no",
        "Drawback serial number",
        FieldKind.TEXT,
        max_length=20,
        pattern=r"[0-9A-Z]{1,20}",
        hint="as in the drawback schedule",
    ),
    FieldSpec("rodtep_amount", "RoDTEP amount (INR)", FieldKind.DECIMAL),
    FieldSpec("drawback_amount", "Drawback amount (INR)", FieldKind.DECIMAL),
    FieldSpec("licence_type", "Licence", FieldKind.CHOICE, choices=LICENCE_TYPES),
    FieldSpec("licence_number", "Licence number", FieldKind.TEXT, max_length=40),
)


def _igst(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    status = d.data.get("igst_status")
    if status == "lut" and not d.data.get("lut_arn"):
        yield error("data.lut_arn", "lut_arn_required", "Exports under LUT need the LUT's ARN.")
    if status == "igst_paid" and not d.data.get("igst_amount"):
        yield error(
            "data.igst_amount",
            "igst_amount_required",
            "Exports on payment of IGST need the IGST amount.",
        )
    if status in ("lut", "bond", "not_applicable") and d.data.get("igst_amount"):
        yield error(
            "data.igst_amount",
            "igst_amount_unexpected",
            "No IGST is paid on exports under LUT or bond; remove the IGST amount.",
        )


def _schemes(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    for line in d.lines:
        prefix = f"lines.{line.line_no}.data"
        scheme = line.data.get("scheme_code")
        drawback = line.data.get("drawback") is True
        if isinstance(scheme, str):
            if scheme not in SCHEME_CODES:
                yield warn(
                    f"{prefix}.scheme_code",
                    "scheme_code_unknown",
                    f"Scheme code {scheme} isn't one we know; check it with your customs broker.",
                )
            drawback = drawback or scheme in DRAWBACK_SCHEMES
            if scheme in LICENCE_SCHEMES and not line.data.get("licence_number"):
                yield error(
                    f"{prefix}.licence_number",
                    "licence_required",
                    f"Scheme {scheme} exports against a licence: add its number.",
                )
            if scheme == "00" and line.data.get("drawback") is True:
                yield error(
                    f"{prefix}.drawback",
                    "free_with_drawback",
                    "A free shipping bill item (scheme 00) doesn't claim drawback.",
                )
        if drawback and not line.data.get("drawback_serial_no"):
            yield error(
                f"{prefix}.drawback_serial_no",
                "drawback_serial_required",
                "Items claiming drawback need the drawback serial number.",
            )
        if bool(line.data.get("licence_type")) != bool(line.data.get("licence_number")):
            missing = "licence_number" if line.data.get("licence_type") else "licence_type"
            yield error(
                f"{prefix}.{missing}",
                "licence_incomplete",
                "Give both the licence type and its number.",
            )


def _sb_type(d: DeclarationInput) -> Iterable[DeclarationIssue]:
    claims_drawback = any(
        ln.data.get("drawback") is True or ln.data.get("scheme_code") in DRAWBACK_SCHEMES
        for ln in d.lines
    )
    if d.data.get("sb_type") == "free" and claims_drawback:
        yield error(
            "data.sb_type",
            "free_sb_with_drawback",
            "A free shipping bill doesn't claim drawback; file it as a drawback shipping bill.",
        )


def _sb_facts(d: DeclarationInput, effects: frozenset[CustomsEffect]) -> dict[str, FieldValue]:
    """The facts the incentive rules read (ADR 0045: `rodtep_claimed`, `drawback_claimed`,
    `egm_filed`), and what the register shows per shipping bill."""
    igst_paid = d.data.get("igst_status") == "igst_paid"
    return {
        "rodtep_claimed": any(ln.data.get("rodtep") is True for ln in d.lines),
        "drawback_claimed": any(
            ln.data.get("drawback") is True or ln.data.get("scheme_code") in DRAWBACK_SCHEMES
            for ln in d.lines
        ),
        "licence_claimed": any(bool(ln.data.get("licence_number")) for ln in d.lines),
        "leo_granted": CustomsEffect.CLEARED in effects,
        "egm_filed": CustomsEffect.EXITED in effects,
        "igst_status": str(d.data["igst_status"]) if "igst_status" in d.data else None,
        # #703: what the shipping bill claims, in INR (2 dp; None when nothing is declared).
        "rodtep_amount": _sum_amounts(ln.data.get("rodtep_amount") for ln in d.lines),
        "drawback_amount": _sum_amounts(ln.data.get("drawback_amount") for ln in d.lines),
        "igst_amount": _sum_amounts([d.data.get("igst_amount")]) if igst_paid else None,
        "igst_paid": igst_paid,
    }


def _sum_amounts(values: Iterable[object]) -> str | None:
    """The sum of the amounts given, as a 2-dp decimal string; None when there is none."""
    found = [_decimal(v) for v in values]
    amounts = [a for a in found if a is not None]
    if not amounts:
        return None
    return f"{sum(amounts, Decimal(0)).quantize(Decimal('0.01')):f}"


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except ArithmeticError:
        return None
    return amount if amount.is_finite() else None


SHIPPING_BILL: Final = DeclarationSchema(
    number_label="Shipping bill number",
    number_pattern=SB_NUMBER,
    number_usual=SB_NUMBER_USUAL,
    number_hint="digits, usually 7",
    office_label="Port code",
    office_pattern=PORT_CODE,
    office_hint="6 characters, e.g. INNSA1",
    office_required_to_file=True,
    value_basis="FOB",
    value_basis_label="FOB value",
    value_tolerance=Decimal("1"),
    fields=SB_FIELDS,
    line_fields=SB_LINE_FIELDS,
    events=(
        EventKind("leo", "Let export order (LEO)", CustomsEffect.CLEARED),
        EventKind(
            "egm",
            "Export general manifest (EGM) filed",
            CustomsEffect.EXITED,
            ref_label="EGM number",
            ref_required=True,
        ),
        EventKind("amendment", "Shipping bill amended", CustomsEffect.AMENDED, "Amendment number"),
    ),
    rules=(_igst, _schemes, _sb_type),
    facts=_sb_facts,
    locks_invoice=True,  # #650: the invoice must match the filed shipping bill
    notes=(
        "Your customs broker (CHA) files the shipping bill on ICEGATE; record its number, date "
        "and port here, then the LEO and EGM when they happen.",
    ),
)

# --- #648 shipping bill proposal (ADR 0720)
# The shipping bill's fields whose difference from the invoice holds up the IGST refund: ICES
# validates each SB-invoice record GSTN sends against the SB, and "SB005 - Invalid Invoice Number"
# is raised when "the invoice number declared in the Invoice Table in the SB does not match the one
# declared in GSTR-1 for the same supply" (no amendment once the EGM is filed). Chennai Customs
# (CBIC), "IGST Refund Response/Error Codes and Rectification procedure" (Aug 2025),
# https://chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf, read
# 2026-12-11. The same table lists SB001 (SB number), SB003 (GSTIN, against the GST returns, not the
# invoice) and SB002/SB006 (EGM); it doesn't say the invoice date or the IGST amount are matched,
# so they are left out. TODO(verify): the fields ICES matches for the IGST refund (SB005 and
# whether the invoice date or IGST amount are matched too).
# The CBIC circulars that set the shipping bill / GSTR-1 matching for the IGST refund are
# Circular 05/2018-Customs (23.02.2018) and Circular 15/2018-Customs (06.06.2018). #955: not yet
# read, so IN-IGST-REFUND-MATCH stays to-verify (verify_register.yaml). The shipping bill's invoice
# number is compared with the GST invoice number filed in GSTR-1 Table 6A (the uploaded line), and
# a difference in the IGST amount or taxable value is a non-blocking check (the refund is paid on
# the lower amount).
IGST_REFUND_MATCH_FIELDS: Final[frozenset[str]] = frozenset({"invoice.number"})
IGST_REFUND_MATCH_VERIFIED: Final = False  # only a qualified person flips this (ADR 0250 §9)
# --- end #648

# Duties, exemptions and licence debits are P1 (CUS-07); the header and events work today.
BILL_OF_ENTRY: Final = DeclarationSchema(
    number_label="Bill of entry number",
    number_pattern=BOE_NUMBER,
    number_usual=BOE_NUMBER_USUAL,
    number_hint="digits, usually 7",
    office_label="Port code",
    office_pattern=PORT_CODE,
    office_hint="6 characters, e.g. INNSA1",
    office_required_to_file=True,
    value_basis="CIF",
    value_basis_label="Assessable value",
    value_tolerance=Decimal("1"),
    fields=(
        FieldSpec(
            "boe_type",
            "Bill of entry type",
            FieldKind.CHOICE,
            choices=(
                ("home_consumption", "Home consumption"),
                ("warehousing", "Warehousing"),
                ("ex_bond", "Ex-bond"),
            ),
        ),
        FieldSpec(
            "iec", "IEC", FieldKind.TEXT, hint="10 characters", normalise=_normaliser(validate_iec)
        ),
    ),
    events=(
        EventKind("ooc", "Out of charge", CustomsEffect.CLEARED, "OOC number"),
        EventKind("amendment", "Bill of entry amended", CustomsEffect.AMENDED, "Amendment number"),
    ),
)
