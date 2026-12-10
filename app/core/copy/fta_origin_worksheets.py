"""#146 FTA origin worksheets (ADR 0287)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

ORIGIN: Final[dict[str, str]] = {
    "worksheet_not_found": "We couldn't find that origin worksheet.",
    "product_not_found": "We couldn't find that product.",
    "product_archived": "This product is archived. Restore it before filling an origin worksheet.",
    "origin_agreement_unknown": "We don't know the trade agreement {code}.",
    "origin_agreement_not_in_force": (
        "{agreement} applies from {date}. Start the worksheet's validity on or after that day."
    ),
    "origin_rule_not_found": "{agreement} has no product-specific rule for HS {hs_code}.",
    "origin_hs_code_required": (
        "This product has no HS code. Add one to the product or enter it on the worksheet."
    ),
    "origin_input_currency_mismatch": (
        "Every input must be in the price currency ({currency}). Convert input {number} first."
    ),
    "origin_currency_invalid": "{currency} isn't a currency we can use for prices.",
    "origin_amount_precision": "{currency} amounts can't have that many decimal places.",
    "origin_validity_order": "The validity can't end before it starts.",
    "origin_supplier_not_found": "We couldn't find the supplier given for input {number}.",
    "origin_evidence_not_found": "We couldn't find the evidence document given for input {number}.",
    "origin_worksheet_not_passing": (
        "Only a worksheet that passes can be confirmed. Fix the inputs or the rule first."
    ),
    "origin_worksheet_confirmed": "This origin worksheet is already confirmed.",
    "audit_created": "Origin worksheet for {agreement} created: {status}",
    "audit_updated": "Origin worksheet for {agreement} changed: {status}",
    "audit_confirmed": "Origin worksheet for {agreement} confirmed",
    "audit_superseded": "Origin worksheet for {agreement} replaced by a new version",
}
ORIGIN_RULE_LABELS: Final[dict[str, str]] = {
    "CTH": "change of tariff heading",
    "CTSH": "change of tariff subheading",
    "CC": "change of chapter",
    "RVC": "regional value content",
    "WO": "wholly obtained",
    "CTH_OR_RVC": "change of tariff heading or regional value content",
}
ORIGIN_RESULT: Final[dict[str, str]] = {
    "pass": "Passes {rule} under {agreement} (rule for HS {prefix}).",
    "fail": "Fails {rule} under {agreement} (rule for HS {prefix}).",
    "level_chapter": "chapter",
    "level_heading": "heading",
    "level_subheading": "subheading",
    "build_down": "build-down",
    "build_up": "build-up",
    "originating_party": "originating ({country}, a party to the agreement)",
    "originating_cumulation": "originating by cumulation ({country})",
    "origin_unknown": "origin unknown: counted as non-originating",
    "non_originating": "non-originating ({country})",
    "shift": "{level} {source} → {target}",
    "no_shift": "{level} {source} → {target}: no change",
    "too_short": "HS code too short to compare the {level}",
    "within_de_minimis": "{note}; within de minimis",
    "not_wholly_obtained": "{note}; a wholly obtained product can't use it",
    "shift_all": "Every non-originating input changes {level}.",
    "shift_de_minimis": (
        "{count} non-originating input(s) don't change {level}, but they are worth {pct} % of"
        " the price, within the {limit} % de minimis."
    ),
    "shift_failed": (
        "{count} non-originating input(s) don't change {level} and are worth {pct} % of the"
        " price, above the {limit} % de minimis."
    ),
    "rvc_met": "Regional value content {rvc} % ({method}) meets the {threshold} % threshold.",
    "rvc_short": "Regional value content {rvc} % ({method}) is below the {threshold} % threshold.",
    "wo_met": "Every input originates in the agreement's countries.",
    "wo_failed": "{count} input(s) don't originate in the agreement's countries.",
}
ORIGIN_EVENTS: Final[dict[str, str]] = {
    "origin_worksheet.created": "Origin worksheet created",
    "origin_worksheet.updated": "Origin worksheet changed",
    "origin_worksheet.confirmed": "Origin worksheet confirmed",
    "origin_worksheet.superseded": "Origin worksheet replaced by a new version",
}
EVENT_LINES.update(
    {
        "origin_worksheet.created": "Origin worksheet for {agreement_code}: {result_status}",
        "origin_worksheet.updated": "Origin worksheet for {agreement_code}: {result_status}",
        "origin_worksheet.confirmed": "Origin worksheet for {agreement_code} confirmed",
        "origin_worksheet.superseded": "Origin worksheet for {agreement_code} replaced",
    }
)
SUBJECT_LABELS.update({"origin_worksheet": "Origin worksheet"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
